"""What a model wrote that is not its answer, taken out in one place before anybody reads it.

Plain text rules, never a model's judgement; fenced blocks and code spans (found as the console's renderer
finds them) are left as written. Taken out: stray reasoning tags (a block opening its line goes whole; a tag
named in a sentence stays); a transcript's role tags and chat-template tokens; steps or messages written out
as text, kept in `Cleaned.steps`/`.results`/`.turns` for the `notice`; a cited number past `given` (`[n]`, `[Sources n, m]`, a range);
a wrapper tag some endpoints add; and an endpoint's repeated writes, moved to `Cleaned.restated` (`_once`, `_again`,
`_retried`, `_twice`). `for_display` applies the same rules to an older row and is idempotent. Never an error
and never slow: an unreadable reply is kept, and every look-ahead is bounded (`_TRIES`, `_READ`,
`_Scrub._closes_in_paragraph`). Tag families from Hermes Agent (MIT, `agent/think_scrubber.py`,
`agent/agent_runtime_helpers.py`); `tests/runs/test_markup.py` holds the shapes.
"""

from __future__ import annotations

import json
import logging
import re
from collections.abc import Collection, Iterable, Mapping
from dataclasses import dataclass, replace
from itertools import islice

__all__ = ["Cleaned", "Screen", "again", "clean", "for_display", "notice", "noticed", "unrun", "ask_again", "label", "without_code"]

log = logging.getLogger(__name__)

_REASONING = frozenset({"think", "thinking", "reason", "reasoning", "thought", "reasoning_scratchpad"})
_CALLS = frozenset({"tool_call", "tool_calls", "toolcall", "function_call", "function_calls"})
_RESULTS = frozenset({"tool_result", "tool_results", "tool_response", "function_results"})
#: An endpoint's wrapper around a structured reply: neither a step nor reasoning, so its tags go alone and its words are the answer.
_WRAPPERS = frozenset({"structuredoutput", "structured_output"})
_NAMES = "|".join(sorted(_REASONING | _CALLS | _RESULTS | _WRAPPERS, key=len, reverse=True))
#: A message the model wrote under a transcript's role: a tool's result or another speaker's words. Any other
#: role (the assistant's own) is a tag that goes alone.
_ROLES = {"tool": "result", "function": "result", "ipython": "result", "user": "turn", "human": "turn", "system": "turn", "developer": "turn"}
#: A chat template's end of a message.
_ENDS = frozenset({"im_end", "eot_id", "eom_id", "end", "endoftext"})

#: One tag: an element of a known family (any prefix; the name ends at a space, `/` or `>`), a transcript's
#: role tag (`<m role="tool">`, `</m1>`), or a chat-template token (`<|im_start|>user`,
#: `<|start_header_id|>`).
_TAG = re.compile(
    rf"<(?P<close>/?)(?:[\w.-]+:)?(?P<name>{_NAMES})(?=[\s/>])[^<>\n]*>"
    r"|<(?P<mclose>/)(?P<m>m\d*)\s*>|<(?P<mopen>m\d*)\s+role\s*=\s*[\"']?(?P<role>[a-z_]+)[\"']?\s*>"
    r"|<\|(?P<im>im_start)\|>(?P<imrole>system|user|assistant|tool|developer|ipython)?"
    r"|<\|(?P<header>start_header_id)\|>(?P<hrole>\w*)<\|end_header_id\|>"
    r"|<\|(?P<token>[a-z][\w.-]*)\|>",
    re.IGNORECASE)
#: A call or a result written as a line, the way the openai-shim's transcript writes them, or Mistral's call prefix.
_CALL_LINE = re.compile(r"^\s*(?:tool_call|function_call)\s*:\s*(?=[{\[])(?P<rest>.*)$|^\s*\[TOOL_CALLS\]\s*(?P<mistral>.*)$", re.IGNORECASE)
_RESULT_LINE = re.compile(r"^\s*(?:tool_result|tool_response|function_result)\s*:\s*\{", re.IGNORECASE)
#: A written result's header (`tool_result: {"id": ...}`) and the source number it carries: what says whether it copies a real result.
_RESULT_HEAD = re.compile(r"^\s*(?:tool_result|tool_response|function_result)\s*:\s*(\{.*)$", re.IGNORECASE | re.MULTILINE)
_SOURCE_OF = re.compile(r"\[Source ([1-9]\d{0,2})\]")
_INVOKE = re.compile(r"<invoke\s+name\s*=\s*\"([^\"]+)\"\s*>(.*?)(?:</invoke>|$)", re.DOTALL | re.IGNORECASE)
#: A parameter's words stop at the next parameter tag, so one that never closes is read to there, not to the end of the text again for each.
_PARAMETER = re.compile(r"<parameter\s+name\s*=\s*\"([^\"]+)\"\s*>((?:(?!</?parameter\b).)*)</parameter>", re.DOTALL | re.IGNORECASE)
_OPENER = re.compile(r"[\[{]")
#: A cited number, or a range of them (`3-5`, `3–5`).
_CITE = r"([1-9]\d{0,2})(?:[ \t]*[-–][ \t]*([1-9]\d{0,2}))?"
#: A citation mark as models write one: `[n]`, `[Source n]`, `[Sources n, m]`, `[n, m and k]`, a range; neither a link's text nor an index (`a[3]`).
_MARK = rf"(?<!\w)\[(?P<named>Sources?:?[ \t]*)?(?P<cites>{_CITE}(?:[ \t]*(?:,|;|,?[ \t]+and)[ \t]*{_CITE})*)\](?!\()"
_SOURCE = re.compile(rf"[ \t]*{_MARK}")
#: What a bare mark follows when it is prose, not a cite: `x = [1]`, `(see [2])`, `index: [3]`, `found in [4]`.
_NOT_CITE_AFTER = re.compile(r"(?:[=(:,\[{]|\b(?:in|of|is|as|to|at|be))$", re.IGNORECASE)
#: A bracket that a cite may follow (`[2][3]`, `[Source 1][2]`); any other `]` before a bare mark makes it a reference link (`[docs][1]`).
_CITE_BEFORE = re.compile(r"\[(?:Sources?:?[ \t]*)?[\d,;\s–-]+\]$")
#: The widest range read as a citation; a wider `[1-200]` is left as written.
_SPAN = 20
#: What could be markup, asked first so an ordinary answer is returned untouched without a parse.
_MAYBE = re.compile(r"<|tool_call|tool_result|tool_response|function_call|\[TOOL_CALLS\]|\[Sources? |\[[1-9]", re.IGNORECASE)
#: Where a second write of the answer may start (`_once`): a paragraph, or a letter glued to the end of a sentence.
_RESTART = re.compile(r"(?:^|\n[ \t]*\n)[ \t]*(?=\S)|(?<=[.!?)\]])(?=[^\W\d_])")
_WORD = re.compile(r"[^\W_]+(?:['’.-][^\W_]+)*")
_MARKER = re.compile(rf"^[ \t>#]*(?:[-*+]|\d+[.)])?[ \t]+|{_MARK}", re.MULTILINE)
_SENTENCE = re.compile(r"(?<=[.!?:])\s+|(?<=[.!?])(?=[A-Z])|\n")

#: A fence as `frontend/src/kernel/ui/Markdown.tsx` draws one: any indent, or under a quote's `>`. A code span
#: is a backtick run and the next run of the same length, whole runs only, so nothing backtracks inside a run.
_FENCE = re.compile(r"^[ \t>]*(`{3,})\s*([^`\n]*)$")
_CODE = re.compile(r"(?<!`)(`+)(?!`)(.+?)(?<!`)\1(?!`)")
_HOLD = ""                                                    # a private-use character no answer holds
_HELD = re.compile(f"{_HOLD}(\\d+){_HOLD}")
_BLANK = re.compile(r"\n[ \t]*\n")

#: How many places in one written-out call the JSON reader tries, and how much it reads, so a huge call is
#: read a few times. A call past them still goes; it is only not named.
_TRIES = 8
_READ = 20_000
#: How many passes `clean` makes at most (`_cleaned`); a reply a model wrote settles in one or two.
_PASSES = 3
#: An answer written twice (`_once`): shared opening words, fewest words said again, the later's share of the
#: first paragraph, the final's share of the earlier write, and how much shorter it may be. Past `SAID_CHARS`
#: a reply is left alone; only the last `SAID_TRIES` openings are read.
SAID_OPENING = 4
SAID_WORDS = 5
SAID_LEAD = 0.65
SAID_SHARE = 0.6
SAID_SIZE = 0.6
SAID_CHARS = 60_000
SAID_TRIES = 8
#: The whole answer said again (`_again`): shared opening words, the earlier's share of the later paragraph,
#: the fewest words per write, how much shorter the later may be, and each write's share of the other's words.
AGAIN_OPENING = 2
AGAIN_LEAD = 0.8
AGAIN_WORDS = 20
AGAIN_SIZE = 0.5
AGAIN_COVERS = 0.45
AGAIN_NEW = 0.5
#: A closing write said twice word for word (`_twice`): the fewest words its paragraphs hold between them.
TWICE_WORDS = 12
#: An owner's message that asks for words said more than once: `_twice` leaves its copies.
ASKED_AGAIN = re.compile(r"\b(?:again|twice|thrice|repeat\w*|(?:two|three|four|five|\d+) times)\b", re.IGNORECASE)
#: The most paragraphs that closing write is read as, so a reply of many short paragraphs is read a few times and not once per paragraph.
TWICE_RUN = 32
#: The model's answer to an endpoint's retry (`_retried`): the longest aside that is a note about it.
RETRY_NOTE_CHARS = 300
#: The endpoint's nudge in a note (an aside, `_ASIDE`): its tool, the CLI's retry request, or "no previous
#: response to retry". "valid tool call" counts only beside a retry, so a note about retrying keeps its words.
_NUDGE = re.compile(
    r"\bStructuredOutput\b|structured-output-enforce|\bretr(?:y|ied|ying) the tool call\b"
    r"|\bvalid tool call\b[^\n]{0,40}?\bretr(?:y|ied|ying)\b"
    r"|\bno (?:previous|prior|earlier) (?:response|reply|answer) to retry\b",
    re.IGNORECASE)
_ASIDE = re.compile(r"^[ \t>*_]*(?:[(\[]|(?:note|n\.b\.|p\.s\.)\b)", re.IGNORECASE)
#: The arguments a step is named by, in this order; else its first string argument.
_TELLING = ("command", "cmd", "query", "q", "url", "path", "file", "name", "task", "prompt")
#: How many steps the notice names before it counts the rest.
NAMED_STEPS = 4

#: The notice, worded so the console's "No tool ran" check (`NoToolRan.tsx`) does not read it as a claim that something was written.
NOTICE_STEPS = "> These steps did not run; the model only wrote them out: {steps}. What it says they returned is not real."
NOTICE_SOME = "> Some steps here did not run; the model only wrote them out. What it says they returned is not real."
NOTICE_SOURCES = "> This answer cites tool results that no step returned."
NOTICE_TURNS = "> A message the model wrote in your name or the system's was taken out."
#: Told to a model whose reply wrote steps out instead of calling them, once a leg (`core.agent.turn`); also
#: the ending of a turn whose replies held only tags.
ASK_AGAIN = ("Your last reply wrote {steps} out as text instead of calling the tools, so nothing ran and that reply was dropped. Call the tools to run "
             "what is still needed, or answer without them. Never write a tool call or a tool result as text.")
#: Told to a model whose answer cited a number no result carries (a failed step has none), once a leg.
ASK_AGAIN_SOURCES = ("Your last reply cited a source number that no tool result carries, so it was dropped. A failed step is not a source: "
                     "answer again from the results you have, citing only their numbers, and say plainly which steps failed.")
ONLY_TAGS = ("The model's reply held no answer, only formatting tags or steps written out as text that did not run, even when it was asked again. "
             "Try again, or pick another model.")

_PROSE, _CALL, _RESULT, _TURN, _THOUGHT = range(5)
_STATES = {"call": _CALL, "result": _RESULT, "turn": _TURN}


@dataclass(frozen=True)
class Cleaned:
    """A reply without its markup. `steps`: written-out calls, `(tool, arguments)` ("" if unnamed); `results`:
    written-out results, `(call id, source number)`, either missing; `turns`: messages in another speaker's
    name; `invented`: source numbers no result carries; `restated`: a repeated answer's other writes."""

    text: str
    steps: tuple[tuple[str, object], ...] = ()
    results: tuple[tuple[str, int | None], ...] = ()
    turns: int = 0
    invented: tuple[int, ...] = ()
    restated: str = ""


def clean(text: str | None, *, given: int | None = None, asked: str | None = None) -> Cleaned:
    """`text` with the markup taken out. `given` is the highest source number handed out (None: no mark is
    judged). `asked` is the owner's message; `_twice` applies only when it is known and asks for no repeat.
    Text with nothing to take out, or unreadable, comes back as it was."""
    text = text or ""
    if _HOLD in text:
        return Cleaned(text)
    try:
        out = _cleaned(text, given) if _MAYBE.search(text) else Cleaned(text)
        final, restated = out.text, []
        twice = (_twice,) if asked is not None and not ASKED_AGAIN.search(asked) else ()
        for rule in (_retried, _once, _again, *twice):
            for _ in range(SAID_TRIES):                                   # three writes go one at a time
                final, went = rule(final)
                if not went:
                    break
                restated.append(went)
        return replace(out, text=final, restated="\n\n".join(restated)) if restated else out
    except Exception:                                                     # noqa: BLE001
        log.warning("a reply's markup could not be read; it is kept as written", exc_info=True)
        return Cleaned(text)


def unrun(said: Iterable[Cleaned], ran: Iterable[tuple] = ()) -> list[tuple[str, object]]:
    """The steps `said` wrote out that match no call that ran (`ran`: the tool and its arguments first, as the loop records a call)."""
    done = {_key(name, arguments) for name, arguments, *_ in ran}
    return [(name, arguments) for one in said for name, arguments in one.steps if _key(name, arguments) not in done]


def notice(said: Iterable[Cleaned], ran: Iterable[tuple] = (), *, ids: Collection[str] = (), given: int | None = None) -> str:
    """The notice an answer opens with for what `said` wrote out, or "".

    A written call matching one that ran (`ran`), or a written result carrying a handed-out source number (at
    most `given`) or a ran call's id (`ids`), is a copy and not named: never say a step that ran did not."""
    try:
        said = list(said)
        steps = unrun(said, ran)
        lines: list[str] = []
        if steps:
            lines.append(NOTICE_STEPS.format(steps=named) if (named := _named(steps)) else NOTICE_SOME)
        elif any(not _copied(result, ids, given) for one in said for result in one.results):
            lines.append(NOTICE_SOME)
        elif any(one.invented for one in said):
            lines.append(NOTICE_SOURCES)
        if any(one.turns for one in said):
            lines.append(NOTICE_TURNS)
        return " ".join([lines[0], *(line.removeprefix("> ") for line in lines[1:])]) if lines else ""
    except Exception:                                                     # noqa: BLE001
        log.warning("the notice for a reply's written-out steps could not be made", exc_info=True)
        return ""


def ask_again(steps: Iterable[tuple[str, object]]) -> str:
    """The loop's line to a model whose reply wrote `steps` out instead of calling them."""
    return ASK_AGAIN.format(steps=f"these steps ({named})" if (named := _named(steps)) else "steps")


def again(said: Cleaned, ran: Iterable[tuple] = (), *, ids: Collection[str] = (), given: int | None = None) -> str:
    """The line to a model whose answer `notice` would open on for its steps, results or sources, or "" (a taken-out turn is only noticed)."""
    if not notice([replace(said, turns=0)], ran, ids=ids, given=given):
        return ""
    steps = unrun([said], ran)
    return ask_again(steps) if steps or not said.invented else ASK_AGAIN_SOURCES


def noticed(text: str, line: str) -> str:
    """`text` under the notice `line`; the notice alone when nothing else was said."""
    if not line:
        return text
    return f"{line}\n\n{text}" if text.strip() else line


class Screen:
    """What of one model call's answer the screen is shown while it streams (`metered.streaming(shown=)`):
    every piece until the words read as an answer written twice (`clean(...).restated`); from then on they are
    held and `done` brings the kept answer. `before` is an answer this call continues (`AgentLoop._folded`).
    Read at a line end or a long piece, so a long answer is read a paragraph at a time."""

    #: A piece this long is read even with no line end in it: a whole write that arrives at once.
    WHOLE = 400

    def __init__(self, before: str = "", *, asked: str | None = None) -> None:
        self._before = f"{before.rstrip()}\n\n" if before.strip() else ""
        self._asked = asked
        self._said = ""
        self._held = False

    def __call__(self, channel: str, piece: str) -> bool:
        if channel != "answer":
            return True
        if self._held:
            return False
        self._said += piece
        if ("\n" in piece or len(piece) >= self.WHOLE) and len(self._said) <= SAID_CHARS and clean(self._before + self._said, asked=self._asked).restated:
            self._held = True
        return not self._held


def for_display(text: str | None) -> str | None:
    """A stored answer as it is shown: cleaned, under its notice. A row cleaned when it was written comes back as it is."""
    if not text:
        return text
    cleaned = clean(text)
    return noticed(cleaned.text, notice([cleaned])) if cleaned.text != text else text


def _named(steps: Iterable[tuple[str, object]]) -> str:
    """The steps as a notice names them, the first `NAMED_STEPS` and a count of the rest; "" when none has a name."""
    named = list(dict.fromkeys(text for name, arguments in steps if (text := label(name, arguments))))
    return ", ".join(named[:NAMED_STEPS]) + (f", and {len(named) - NAMED_STEPS} more" if len(named) > NAMED_STEPS else "")


def label(name: str, arguments: object) -> str:
    """A step as a notice names it: the tool, and the argument that tells which call it was, as code."""
    if not name:
        return ""
    value = ""
    if isinstance(arguments, Mapping):
        strings = {key: item for key, item in arguments.items() if isinstance(item, str) and item.strip()}
        value = next((strings[key] for key in _TELLING if key in strings), next(iter(strings.values()), ""))
    elif isinstance(arguments, str):
        value = arguments
    value = " ".join(value.replace("`", "'").split())
    if len(value) > 60:
        value = value[:59].rstrip() + "…"
    return f"{name} `{value}`" if value else name


def _cleaned(text: str, given: int | None) -> Cleaned:
    """The passes run until one changes nothing: taking a tag out can leave a written call at the start of its line, and a stored row cleaned
    again for display must read the same, not gain a second notice."""
    out = Cleaned(text)
    for _ in range(_PASSES):
        one = _pass(out.text, given)
        if one is None:
            break
        out = Cleaned(one.text, out.steps + one.steps, out.results + one.results, out.turns + one.turns, out.invented + one.invented)
        if not _MAYBE.search(out.text):
            break
    return out


def _pass(text: str, given: int | None) -> Cleaned | None:
    """One pass of the rules over `text`; None when it takes nothing out."""
    masked, held = _mask(text)
    scrub = _Scrub(masked)
    prose = scrub.prose()
    invented: list[int] = []

    def judged(mark: re.Match) -> str:
        cited = _cited(mark.group("cites"))
        if given is None or not cited or (len(cited) == 1 and cited[0] <= given) or not _cites(mark, cited, given):
            return mark.group(0)
        invented.extend(n for n in cited if n > given)
        kept = "".join(f"[{n}]" for n in cited if n <= given)
        return f"{mark.group(0)[:len(mark.group(0)) - len(mark.group(0).lstrip())]}{kept}" if kept else ""

    prose = _SOURCE.sub(judged, prose)
    if prose == masked:
        return None
    prose = re.sub(r"\n{3,}", "\n\n", prose).strip()
    return Cleaned(_HELD.sub(lambda m: held[int(m.group(1))], prose), tuple(scrub.steps), tuple(scrub.results), scrub.turns,
                   tuple(invented))


def _cites(mark: re.Match, cited: list[int], given: int) -> bool:
    """Whether a mark is a cite to judge. `[Source n]`/`[Sources …]` always is. A bare one is ordinary prose (`x = [1, 2, 3]`, `[1, 10]`,
    `[1-5]`, a reference definition `[1]: https://…` or link `[docs][1]`) unless the turn handed out numbers and it sits where a cite sits;
    a bare list or range is then only drawn as chips when every number in it was handed out, never read as invented."""
    if mark.group("named"):
        return True
    line = mark.string[:mark.start()].rpartition("\n")[2].strip()
    if given <= 0 or (not line and mark.string.startswith(":", mark.end())):
        return False
    if line.endswith("]") and not _CITE_BEFORE.search(line):
        return False
    if _NOT_CITE_AFTER.search(line):
        return False
    return len(cited) == 1 or max(cited) <= given


def _cited(words: str) -> list[int]:
    """The numbers a mark's words cite, each once, a range spelled out; none for a range wider than `_SPAN`."""
    out: list[int] = []
    for low, high in re.findall(_CITE, words):
        first, last = int(low), int(high or low)
        if not 0 <= last - first <= _SPAN:
            return []
        out.extend(n for n in range(first, last + 1) if n not in out)
    return out


def _once(text: str) -> tuple[str, str]:
    """`text` as its final write and the earlier writes that went; `(text, "")` when written once. Written
    twice only when a later paragraph or glued sentence opens with the reply's first words and says its first
    paragraph again (`_restates`), the final write holds most of the earlier's words and is not much shorter,
    and holds every number and name the earlier gave (code aside): a refrain or a different answer stays."""
    if len(text) > SAID_CHARS:
        return text, ""
    masked, held = _mask(text)
    opening = _words(masked[:200], held)[:SAID_OPENING]
    if len(opening) < SAID_OPENING:
        return text, ""
    first = _BLANK.search(masked)
    starts = [m.end() for m in _RESTART.finditer(masked) if m.end() and _words(masked[m.end():m.end() + 200], held)[:SAID_OPENING] == opening]
    for start in reversed(starts[-SAID_TRIES:]):
        lead = masked[:min(first.start() if first else start, start)].strip()
        later = masked[start:]
        if "\n" in lead:
            continue
        if _restates(lead, later[:m.start()] if (m := _BLANK.search(later)) else later, held) and _restates(
                masked[:start], later, held, share=SAID_SHARE, size=SAID_SIZE):
            return _unheld(later, held), _unheld(masked[:start], held)
    return text, ""


def _again(text: str) -> tuple[str, str]:
    """`text` as its first write and the later write that said it again; `(text, "")` when said once. Said
    again only when a later paragraph opens as one of the reply's first two (same first two words, its words
    and every number and name), the later write is not much shorter, and each holds a good share of the
    other's distinct words: a closing summary is too short, a different section stays."""
    if len(text) > SAID_CHARS:
        return text, ""
    masked, held = _mask(text)
    breaks = list(_BLANK.finditer(masked))
    paragraphs = list(zip([0, *(b.end() for b in breaks)], [*(b.start() for b in breaks), len(masked)]))
    leads = [_words(masked[start:end], held) for start, end in paragraphs[:2]]
    tried = 0
    for at in range(1, len(paragraphs)):
        start, end = paragraphs[at]
        opening = _words(masked[start:end], held)
        if len(opening) < AGAIN_OPENING:
            continue
        for lead in leads[:at]:
            known = set(lead)
            if (opening[:AGAIN_OPENING] != lead[:AGAIN_OPENING] or sum(word in known for word in set(opening)) < AGAIN_LEAD * len(set(opening))
                    or not _facts(masked[start:end]) <= known):
                continue
            tried += 1
            first, later = _words(masked[:start], held), _words(masked[start:], held)
            shared = len(set(first) & set(later))
            if (min(len(first), len(later)) >= AGAIN_WORDS and len(later) >= AGAIN_SIZE * len(first)
                    and shared >= AGAIN_COVERS * len(set(first)) and shared >= AGAIN_NEW * len(set(later))):
                return _unheld(masked[:start], held), _unheld(masked[start:], held)
            break
        if tried >= SAID_TRIES:
            break
    return text, ""


def _twice(text: str) -> tuple[str, str]:
    """`text` without the closing paragraphs that repeat the run just before them word for word, and those;
    `(text, "")` when none do. Only when the reply ends with that run, each paragraph one line of prose with
    `TWICE_WORDS` words between them: a stanza, a short refrain, or one with a verse between, stays."""
    if len(text) > SAID_CHARS:
        return text, ""
    masked, held = _mask(text.rstrip())
    breaks = list(_BLANK.finditer(masked))
    spans = list(zip([0, *(b.end() for b in breaks)], [*(b.start() for b in breaks), len(masked)]))
    parts = [_unheld(masked[start:end], held) for start, end in spans]
    flat = [" ".join(part.split()) for part in parts]
    for size in range(1, min(len(parts) // 2, TWICE_RUN) + 1):
        if (flat[len(flat) - size:] == flat[len(flat) - 2 * size:len(flat) - size]
                and not any("\n" in part for part in parts[len(parts) - size:])
                and sum(len(_words(masked[start:end], held)) for start, end in spans[len(parts) - size:]) >= TWICE_WORDS):
            cut = spans[len(parts) - size][0]
            return _unheld(masked[:cut], held), _unheld(masked[cut:], held)
    return text, ""


def _retried(text: str) -> tuple[str, str]:
    """`text` without the model's answer to an endpoint's retry, and that answer; `(text, "")` when there was
    none. The note is a short aside past the first paragraph carrying `_NUDGE`; it goes with the second write
    it closes, the split whose sides are about as long (`AGAIN_SIZE`) and share words (`AGAIN_COVERS`,
    `AGAIN_NEW`). With no such split the note alone goes."""
    if len(text) > SAID_CHARS or not _NUDGE.search(text):
        return text, ""
    masked, held = _mask(text)
    breaks = list(_BLANK.finditer(masked))
    paragraphs = [masked[start:end] for start, end in zip([0, *(b.end() for b in breaks)], [*(b.start() for b in breaks), len(masked)])]
    notes = {at for at, part in enumerate(paragraphs) if at and _is_note(part)}
    if not notes:
        return text, ""
    words = [[] if at in notes else _words(part, held) for at, part in enumerate(paragraphs)]
    best, split = 0.0, 0
    first: list[str] = []
    for at in range(1, min(notes) + 1):                                   # the later write begins at a paragraph, the note's at the latest
        first += words[at - 1]
        later = [word for part in words[at:] for word in part]
        if not first or not AGAIN_SIZE <= len(later) / len(first) <= 1 / AGAIN_SIZE:
            continue
        shared = len(set(first) & set(later))
        alike = shared ** 2 / (len(set(first)) * len(set(later)))
        if shared >= AGAIN_COVERS * len(set(first)) and shared >= AGAIN_NEW * len(set(later)) and alike >= best:
            best, split = alike, at
    went = {*notes, *(range(split, len(paragraphs)) if split else ())}
    kept = [part for at, part in enumerate(paragraphs) if at not in went]
    return (_unheld("\n\n".join(kept), held),
            _unheld("\n\n".join(part for at, part in enumerate(paragraphs) if at in went), held))


def _is_note(paragraph: str) -> bool:
    """Is `paragraph` the model's note to an endpoint's retry: a short aside carrying the nudge's signature (`_NUDGE`)."""
    part = paragraph.strip()
    return 0 < len(part) <= RETRY_NOTE_CHARS and bool(_ASIDE.match(part) and _NUDGE.search(part))


def _unheld(masked: str, held: list[str]) -> str:
    return _HELD.sub(lambda m: held[int(m.group(1))], masked).strip()


def _restates(earlier: str, later: str, held: list[str], *, share: float = SAID_LEAD, size: float = 0.0) -> bool:
    """Does `later` say `earlier` again: at least `share` of its words, at least `size` times as many, and every number and name it gave."""
    said, again = _words(earlier, held), _words(later, held)
    known = set(again)
    return (len(said) >= SAID_WORDS and sum(word in known for word in said) >= share * len(said) and len(again) >= size * len(said)
            and _facts(earlier) <= known)


def _words(masked: str, held: list[str]) -> list[str]:
    """The words of a masked part, its code read back in, without list, heading and quote marks or source marks."""
    return _WORD.findall(_MARKER.sub(" ", _HELD.sub(lambda m: f" {held[int(m.group(1))]} ", masked)).casefold())


def _facts(masked: str) -> set[str]:
    """The numbers and names a masked part's prose gives: a word with a digit, or a capital past a sentence's first word ("I" aside)."""
    out: set[str] = set()
    for sentence in _SENTENCE.split(_MARKER.sub(" ", _HELD.sub(" ", masked)).replace("*", " ")):
        for at, word in enumerate(_WORD.findall(sentence)):
            if any(ch.isdigit() for ch in word) or (at and word[0].isupper() and word.split("'")[0].split("’")[0] != "I"):
                out.add(word.casefold())
    return out


def _mask(text: str) -> tuple[str, list[str]]:
    """`text` with each fenced block and each inline code span held out behind a placeholder, and what was held, in order."""
    held: list[str] = []

    def hold(part: str) -> str:
        held.append(part)
        return f"{_HOLD}{len(held) - 1}{_HOLD}"

    out: list[str] = []
    lines = text.split("\n")
    at = 0
    while at < len(lines):
        fence = _FENCE.match(lines[at])
        if fence:
            close = re.compile(r"^[ \t>]*`{%d,}\s*$" % len(fence.group(1)))
            end = next((i for i in range(at + 1, len(lines)) if close.match(lines[i])), len(lines))
            out.append(hold("\n".join(lines[at:end + 1])))
            at = end + 1
            continue
        out.append(_CODE.sub(lambda m: hold(m.group(0)), lines[at]))
        at += 1
    return "\n".join(out), held


def without_code(text: str, *, block: str, span: str) -> str:
    """`text` with `block` on a line of its own for each fenced block and `span` for each inline code span."""
    masked, held = _mask(text.replace(_HOLD, ""))
    return _HELD.sub(lambda m: f"\n{block}\n" if _FENCE.match(held[int(m.group(1))].split("\n", 1)[0]) else span, masked)


def _family(tag: re.Match) -> tuple[str, str, bool]:
    """`(family, name, closing)` of one tag. Family: `thought`, `call`, `result`, `turn` (another speaker's),
    `speaker` (the assistant's), `end` (a template's end of message), `wrapper` (`_WRAPPERS`) or `other`; the
    name is what closes it (`m`, `tool_call`, `|`)."""
    if tag.group("name") is not None:
        name = tag.group("name").lower()
        family = "thought" if name in _REASONING else "call" if name in _CALLS else "wrapper" if name in _WRAPPERS else "result"
        return family, name, bool(tag.group("close"))
    if tag.group("m") is not None:
        return "other", tag.group("m").lower(), True
    if tag.group("mopen") is not None:
        return _ROLES.get(tag.group("role").lower(), "speaker"), tag.group("mopen").lower(), False
    if tag.group("im") is not None or tag.group("header") is not None:
        return _ROLES.get((tag.group("imrole") or tag.group("hrole") or "").lower(), "speaker"), "|", False
    return ("end", "|", True) if tag.group("token").lower() in _ENDS else ("other", "|", False)


class _Scrub:
    """One pass over a masked reply's lines: the prose it keeps, and what it wrote out (`steps`, `results`, `turns`)."""

    def __init__(self, masked: str) -> None:
        self.lines = masked.split("\n")
        self.steps: list[tuple[str, object]] = []
        self.results: list[tuple[str, int | None]] = []
        self.turns = 0
        # The open element: its state, the name that closes it ("" for a line-opened one), the line its close
        # was seen on past a blank line, and its words (a call read for steps, a result for its header).
        self.state, self.waiting, self.until = _PROSE, "", -1
        self.body: list[str] = []
        self.spoken = False
        self._blank: list[int] | None = None
        self._closes: dict[str, tuple[list[int], list[int]]] = {}

    def prose(self) -> str:
        out: list[str] = []
        for at, line in enumerate(self.lines):
            if self.state in (_CALL, _RESULT, _TURN) and at > self.until:
                # AN ELEMENT ENDS AT A BLANK LINE OR THE NEXT WRITTEN CALL, closed or not, unless its own close comes first (`_goes_on`).
                if _CALL_LINE.match(line) or (not line.strip() and (self.state == _CALL or not self._goes_on(at))):
                    self._end()
            kept: list[str] = []
            named: set[str] = set()
            tagged, end, self.spoken = False, 0, False                # `spoken`: the line has kept words before the tag at hand
            for tag in _TAG.finditer(line):
                self._take(line[end:tag.start()], kept)
                tagged, end = True, tag.end()
                self._tag(tag, at, kept, named)
            self._take(line[end:], kept)
            if self.state in (_CALL, _RESULT):
                self.body.append("\n")
            words = "".join(kept)
            if self.state != _PROSE:
                if words.strip():
                    out.append(words)                                # what the line said before an element opened on it
                continue
            if (written := _CALL_LINE.match(words)) is not None:
                rest = written.group("rest") if written.group("rest") is not None else written.group("mistral")
                if _parsed(rest) is None:                            # a call written over several lines: read to its end
                    self._open("call", "")
                    self.body.append(rest + "\n")
                else:
                    self.steps.extend(_calls_in(rest))
                continue
            if _RESULT_LINE.match(words):
                self._open("result", "")
                self.body.append(words + "\n")
                continue
            if tagged and not words.strip():
                continue                                             # a line that held only tags goes whole
            out.append(words)
        if self.state != _PROSE:
            self._end()
        return "\n".join(out)

    def _take(self, words: str, kept: list[str]) -> None:
        """Words of the line where the state puts them: the prose kept, an open call's or result's words read later, any other gone."""
        if self.state == _PROSE:
            kept.append(words)
            self.spoken = self.spoken or bool(words.strip())
        elif self.state in (_CALL, _RESULT):
            self.body.append(words)

    def _tag(self, tag: re.Match, at: int, kept: list[str], named: set[str]) -> None:
        """The state after one tag on line `at`. Inside an element only its own close counts, but a result or a message that has not closed
        ends where the next message, call or result opens."""
        family, name, closing = _family(tag)
        if family == "wrapper":
            return                                                   # a wrapper goes alone, wherever it stands
        if self.state == _PROSE:
            if family == "thought":
                if closing and name in named:
                    named.discard(name)
                    kept.append(tag.group(0))                        # the partner of a tag the sentence named
                elif not closing and self.spoken:
                    named.add(name)
                    kept.append(tag.group(0))                        # named inside a sentence: the answer is talking about it
                elif not closing and self._closes_in_paragraph(at, tag.end(), name):
                    self.state, self.waiting = _THOUGHT, name
                return
            if not closing and family in _STATES:
                self._open(family, name)
            return
        if closing:
            if name == self.waiting or (not self.waiting and family != "thought"):
                self._end()
            return
        if self.state in (_RESULT, _TURN) and family in ("call", "result", "turn", "speaker"):
            self._end()
            self._tag(tag, at, kept, named)

    def _open(self, family: str, name: str) -> None:
        self.state, self.waiting, self.until, self.body = _STATES[family], name, -1, []
        self.turns += family == "turn"

    def _end(self) -> None:
        """Back to prose: a call hands over the calls it held, a result its header and source."""
        if self.state == _CALL:
            self.steps.extend(_calls_in("".join(self.body)))
        elif self.state == _RESULT:
            self.results.append(_result_of("".join(self.body)))
        self.state, self.waiting, self.until, self.body = _PROSE, "", -1, []

    def _goes_on(self, at: int) -> bool:
        """Whether the open result or message goes on past the blank line `at`: its own close comes before any other tag or written step, and
        something follows that close. Each element asks once, and stops at the first tag, so the reads do not overlap."""
        for j in range(at + 1, len(self.lines)):
            line = self.lines[j]
            if _CALL_LINE.match(line) or _RESULT_LINE.match(line):
                return False
            tag = _TAG.search(line)
            if tag is None:
                continue
            family, name, closing = _family(tag)
            if family == "wrapper":
                continue
            if not closing or not (name == self.waiting or (not self.waiting and family != "thought")):
                return False
            if line[tag.end():].strip() or any(later.strip() for later in islice(self.lines, j + 1, None)):
                self.until = j
                return True
            return False
        return False

    def _closes_in_paragraph(self, at: int, offset: int, name: str) -> bool:
        """Whether a `name` block opened on line `at`, its tag ending at `offset`, closes before its paragraph ends. Read from an index built
        once per name, so a reply of a thousand open tags is not read a thousand times."""
        if self._blank is None:
            self._blank, ahead = [0] * len(self.lines), len(self.lines)
            for i in range(len(self.lines) - 1, -1, -1):
                ahead = i if not self.lines[i].strip() else ahead
                self._blank[i] = ahead
        if name not in self._closes:
            close = re.compile(rf"</(?:[\w.-]+:)?{re.escape(name)}\s*>", re.IGNORECASE)
            last = [max((m.end() for m in close.finditer(line)), default=-1) for line in self.lines]
            first, ahead = [0] * (len(self.lines) + 1), len(self.lines)
            first[-1] = ahead
            for i in range(len(self.lines) - 1, -1, -1):
                ahead = i if last[i] >= 0 else ahead
                first[i] = ahead
            self._closes[name] = (last, first)
        last, first = self._closes[name]
        return last[at] > offset or first[at + 1] < self._blank[at]


def _result_of(body: str) -> tuple[str, int | None]:
    """A written result's call id (its `tool_result: {"id": ...}` header) and the source number it carries, either missing."""
    head = _RESULT_HEAD.search(body)
    parsed = _parsed(head.group(1)) if head else None
    ident = parsed.get("id") if isinstance(parsed, Mapping) else None
    source = _SOURCE_OF.search(body)
    return (ident if isinstance(ident, str) else ""), (int(source.group(1)) if source else None)


def _copied(result: tuple[str, int | None], ids: Collection[str], given: int | None) -> bool:
    """Whether a written result copies one a tool returned: it names a call that ran, or a source number the conversation handed out."""
    ident, source = result
    return bool(ident and ident in ids) or (source is not None and given is not None and source <= given)


def _parsed(words: str) -> object | None:
    """The JSON value `words` opens with, or None (also for JSON nested past what the reader can hold)."""
    words = words.strip()
    if not words:
        return None
    try:
        return json.JSONDecoder().raw_decode(words)[0]
    except (ValueError, RecursionError):
        return None


def _calls_in(words: str) -> list[tuple[str, object]]:
    """The calls a written-out call holds, `(tool, arguments)` each: JSON objects first, then `<invoke name=...>` elements; one unnamed call
    when neither can be read. At most `_TRIES` places that are not JSON are tried, in the first `_READ` characters."""
    words = words[:_READ]
    found: list[tuple[str, object]] = []
    decoder, at, missed = json.JSONDecoder(), 0, 0
    while missed < _TRIES and (start := _OPENER.search(words, at)) is not None:
        try:
            value, at = decoder.raw_decode(words, start.start())
        except (ValueError, RecursionError):
            missed, at = missed + 1, start.start() + 1
            continue
        found += [one for item in (value if isinstance(value, list) else [value]) if (one := _call_of(item)) is not None]
    if not found:
        found = [(name, dict(_PARAMETER.findall(body))) for name, body in _INVOKE.findall(words)]
    return found or [("", {})]


def _call_of(item: object) -> tuple[str, object] | None:
    """One written call as `(tool, arguments)`, read the way the console's failed-call check reads one (`ToolCallAsAnswer.tsx`)."""
    if not isinstance(item, Mapping):
        return None
    function = item.get("function")
    function = function if isinstance(function, Mapping) else {}
    name = item.get("name") or item.get("tool") or function.get("name")
    if not isinstance(name, str) or not name:
        return None
    arguments = next((item[key] for key in ("arguments", "parameters", "input", "args") if key in item), function.get("arguments", {}))
    return re.sub(r"[^\w.:-]", "", name)[:64], _arguments(arguments)


def _arguments(arguments: object) -> object:
    """Arguments as an object: a JSON string of one is read (the OpenAI wire writes them so)."""
    if isinstance(arguments, str):
        parsed = _parsed(arguments)
        return parsed if isinstance(parsed, dict) else arguments
    return dict(arguments) if isinstance(arguments, Mapping) else arguments


def _key(name: str, arguments: object) -> tuple[str, str]:
    """A step as it is compared with a call that ran: its tool and its arguments, written one way. Arguments that cannot be written match nothing."""
    try:
        return name, json.dumps(_arguments(arguments), sort_keys=True, default=str)
    except (TypeError, ValueError, RecursionError):
        return name, f"\0{id(arguments)}"
