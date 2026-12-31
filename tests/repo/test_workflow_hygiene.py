"""The hygiene wall for every workflow in .github/workflows: what keeps CI safe once the repository."""

from __future__ import annotations

import re
from pathlib import Path

import pytest
import yaml

from tests.repo.test_workflow_pins import _unpinned

WORKFLOWS = sorted((Path(__file__).resolve().parents[2] / ".github" / "workflows").glob("*.y*ml"))

#: (workflow, job) -> why that job's checkout keeps the token in .git/config. Empty: no job pushes with a checkout's token.
ALLOWED_PERSIST: dict[tuple[str, str], str] = {}

#: The GitHub-hosted labels the workflows use (`windows-latest` only for install-windows.yml: `install.sh` under Git Bash).
#: Anything else (another label, a list, an expression, a group) may be a self-hosted runner: a self-hosted runner can
#: carry a label such as `ubuntu-custom`.
#: `ubuntu-24.04-arm` is GitHub's own arm64 runner (free for a public repository), which the weekly's `arm64` job starts the images on:
#: only a native machine says whether they start, and QEMU (release.yml's build) cannot be asked that.
HOSTED = frozenset({"ubuntu-latest", "ubuntu-24.04", "ubuntu-22.04", "ubuntu-24.04-arm", "windows-latest"})

PR_EVENTS = ("pull_request", "pull_request_target")

#: The triggers only someone with write access can cause. Every other one a stranger can: a fork's PR, a comment, a star.
TRUSTED = frozenset({"schedule", "workflow_dispatch", "push", "workflow_call"})


class _Opaque:
    """A value the wall cannot know. `truth` is what its truthiness is known to be: None (either), True or False."""

    def __init__(self, name: str, truth):
        self.name, self.truth = name, truth

    def __repr__(self) -> str:
        return self.name


UNKNOWN = _Opaque("UNKNOWN", None)
TRUTHY = _Opaque("TRUTHY", True)    # truthy, its value unknown
FALSY = _Opaque("FALSY", False)     # falsy, its value unknown

#: The two repository names, known only against each other: for a fork they differ. Against a literal they are unknown,
#: so `github.repository == 'acme/openassist'` proves nothing (it is true in that repository, a fork's PR included).
HEAD_REPO = _Opaque("HEAD_REPO", True)
BASE_REPO = _Opaque("BASE_REPO", True)
_NAMES = (HEAD_REPO, BASE_REPO)

#: What a fork's event is known to say. Every other value is UNKNOWN and may be anything: the actor, a draft, a label
#: and every other field of the payload are the stranger's to choose.
FORK = {
    "github.event.pull_request.head.repo.full_name": HEAD_REPO,
    "github.repository": BASE_REPO,
}

_TOKEN = re.compile(r"\s*(?:(?P<str>'(?:[^']|'')*')|(?P<op>&&|\|\||==|!=|<=|>=|<|>|!|\(|\)|,)"
                    r"|(?P<num>-?\d+(?:\.\d+)?)|(?P<name>[A-Za-z_][\w.*-]*))")


def _tokens(expr: str) -> list[tuple[str, object]]:
    out, pos, expr = [], 0, expr.strip()
    while pos < len(expr):
        found = _TOKEN.match(expr, pos)
        if not found or found.end() == pos:
            raise ValueError(f"cannot read {expr[pos:]!r}")
        pos = found.end()
        kind = found.lastgroup
        text = found.group(kind)
        if kind == "str":
            out.append(("val", text[1:-1].replace("''", "'")))
        elif kind == "num":
            out.append(("val", float(text)))
        elif kind == "name" and text in ("true", "false", "null"):
            out.append(("val", {"true": True, "false": False, "null": None}[text]))
        else:
            out.append((kind, text))
    return out


def _truth(value):
    """True, False or None (either)."""
    if isinstance(value, _Opaque):
        return value.truth
    return bool(value)


def _and(a, b):
    """GitHub's `&&` gives an operand: the left when it is falsy, else the right."""
    ta = _truth(a)
    if ta is False:
        return a
    if ta is True:
        return b
    return FALSY if _truth(b) is False else UNKNOWN


def _or(a, b):
    """GitHub's `||` gives an operand: the left when it is truthy, else the right (the `a && 'x' || 'y'` ternary)."""
    ta = _truth(a)
    if ta is True:
        return a
    if ta is False:
        return b
    return TRUTHY if _truth(b) is True else UNKNOWN


def _not(a):
    t = _truth(a)
    return UNKNOWN if t is None else not t


def _eq(a, b):
    """Known values of one type only: GitHub casts across types (`null == ''`, `false == ''` are true), the wall does not."""
    if any(a is n for n in _NAMES) and any(b is n for n in _NAMES):
        return a is b
    if isinstance(a, _Opaque) or isinstance(b, _Opaque):
        return UNKNOWN
    if type(a) is not type(b):
        return UNKNOWN
    if isinstance(a, str):
        return a.lower() == b.lower()
    return a == b


class _Parser:
    def __init__(self, expr: str, context: dict):
        self.toks, self.i, self.ctx = _tokens(expr), 0, context

    def _peek(self):
        return self.toks[self.i] if self.i < len(self.toks) else (None, None)

    def _take(self, text=None):
        tok = self._peek()
        if text is not None and tok[1] != text:
            raise ValueError(f"expected {text!r}, got {tok!r}")
        self.i += 1
        return tok

    def parse(self):
        value = self._or()
        if self.i != len(self.toks):
            raise ValueError(f"trailing {self.toks[self.i:]!r}")
        return value

    def _or(self):
        value = self._and()
        while self._peek()[1] == "||":
            self._take()
            value = _or(value, self._and())
        return value

    def _and(self):
        value = self._cmp()
        while self._peek()[1] == "&&":
            self._take()
            value = _and(value, self._cmp())
        return value

    def _cmp(self):
        value = self._unary()
        while self._peek()[1] in ("==", "!=", "<", ">", "<=", ">="):
            op = self._take()[1]
            other = self._unary()
            if op == "==":
                value = _eq(value, other)
            elif op == "!=":
                value = _not(_eq(value, other))
            else:
                value = UNKNOWN
        return value

    def _unary(self):
        if self._peek()[1] == "!":
            self._take()
            return _not(self._unary())
        return self._primary()

    def _primary(self):
        kind, text = self._take()
        if kind == "val":
            return text
        if text == "(":
            value = self._or()
            self._take(")")
            return value
        if kind == "name":
            if self._peek()[1] == "(":
                self._take("(")
                while self._peek()[1] != ")":
                    self._or()
                    if self._peek()[1] == ",":
                        self._take()
                self._take(")")
                return True if text == "always" else UNKNOWN   # success(), cancelled(), contains(), ... may be anything
            return self.ctx.get(text, UNKNOWN)
        raise ValueError(f"unexpected {text!r}")


def evaluate(expr, context: dict):
    """True, False or UNKNOWN: whether `if: expr` runs the job under `context`, any value it does not name being anything."""
    if isinstance(expr, bool):
        return expr
    text = str(expr).strip()
    if text.startswith("${{") and text.endswith("}}"):
        text = text[3:-2]
    t = _truth(_Parser(text, context).parse())
    return UNKNOWN if t is None else t


def _stranger_contexts(events):
    """One context per trigger a stranger can cause: a fork's PR events, and every trigger outside TRUSTED."""
    out = []
    for event in events:
        if event in PR_EVENTS:
            out.append({**FORK, "github.event_name": event})
        elif event not in TRUSTED:
            out.append({"github.repository": FORK["github.repository"], "github.event_name": event})
    return out


def _on(doc: dict) -> dict:
    on = doc.get("on", doc.get(True))
    if isinstance(on, str):
        return {on: None}
    if isinstance(on, list):
        return dict.fromkeys(on)
    return on or {}


def _hosted(runs_on) -> bool:
    return isinstance(runs_on, str) and runs_on in HOSTED


def _runs_on(job: dict):
    """A job's runner. A call to a workflow of this repository runs where that file's jobs say: the first that is not
    hosted, else the first."""
    uses = str(job.get("uses", ""))
    if not uses.startswith("./.github/workflows/"):
        return job.get("runs-on")
    called = [j.get("runs-on") for j in yaml.safe_load((WORKFLOWS[0].parent / Path(uses).name).read_text(encoding="utf-8"))["jobs"].values()]
    return next((r for r in called if not _hosted(r)), called[0])


#: A checkout `ref` that names the pull request's own code.
_PR_HEAD = re.compile(r"github\.event\.pull_request\.(head|merge_commit_sha)|github\.head_ref|refs/pull/|github\.event\.number"
                      r"|github\.event\.workflow_run\.head")


def violations(name: str, text: str) -> list[str]:
    doc = yaml.safe_load(text)
    found = [f"{name}: unpinned `{line}`" for line in _unpinned(text)]
    events = list(_on(doc))
    for job_name, job in (doc.get("jobs") or {}).items():
        where = f"{name}:{job_name}"
        if "permissions" not in job:
            found.append(f"{where}: no `permissions:`")
        elif job["permissions"] == "write-all":
            found.append(f"{where}: `permissions: write-all`")
        for step in job.get("steps") or []:
            uses, with_ = str(step.get("uses", "")), step.get("with") or {}
            label = step.get("name") or step.get("id") or "a step"
            if uses.startswith("actions/checkout@"):
                if with_.get("persist-credentials", True) is not False and (name, job_name) not in ALLOWED_PERSIST:
                    found.append(f"{where}: a checkout without `persist-credentials: false`")
                if {"pull_request_target", "workflow_run"} & set(events) and _PR_HEAD.search(str(with_.get("ref", ""))):
                    found.append(f"{where}: a stranger-triggered job checks out the PR's head")
            if "${{" in str(step.get("run", "")):
                found.append(f"{where}: an expression interpolated into `run:` ({label})")
            if uses.startswith("actions/github-script@") and "${{" in str(with_.get("script", "")):
                found.append(f"{where}: an expression interpolated into `script:` ({label})")
        if not _hosted(_runs_on(job)):
            for ctx in _stranger_contexts(events):
                if evaluate(job.get("if", True), ctx) is not False:
                    found.append(f"{where}: a stranger's {ctx['github.event_name']} can reach runner {_runs_on(job)!r}")
    return found


def test_there_are_workflows_to_check():
    assert len(WORKFLOWS) >= 5, "fewer workflows than expected: this wall would pass for the wrong reason"


@pytest.mark.parametrize("path", WORKFLOWS, ids=lambda p: p.name)
def test_every_workflow_keeps_the_hygiene_rules(path):
    assert violations(path.name, path.read_text(encoding="utf-8")) == []


def test_a_public_repository_never_registers_a_self_hosted_runner():
    """Every job asks for a literal GitHub-hosted label: no list, no expression, no variable that could name a runner of ours.
    A job that calls a workflow of this repository runs where that file says, and that file is checked here too; a call to
    another repository's workflow is refused."""
    jobs = [(path.name, name, job) for path in WORKFLOWS for name, job in yaml.safe_load(path.read_text(encoding="utf-8"))["jobs"].items()]
    called = {(f, n): job["uses"] for f, n, job in jobs if "uses" in job}
    assert all(uses.startswith("./.github/workflows/") for uses in called.values()), called
    found = {(f, n): job["runs-on"] for f, n, job in jobs if "uses" not in job and not _hosted(job["runs-on"])}
    assert found == {}


def test_the_allow_list_names_only_jobs_that_exist_each_with_its_reason():
    jobs = {(p.name, j) for p in WORKFLOWS for j in yaml.safe_load(p.read_text(encoding="utf-8"))["jobs"]}
    for key, reason in ALLOWED_PERSIST.items():
        assert key in jobs and reason.strip(), key


def test_a_forks_pull_request_reaches_only_hosted_jobs():
    """The rule, named on today's files: under a fork's event every job that may run off GitHub's hosted runners is false."""
    reachable = []
    for path in WORKFLOWS:
        doc = yaml.safe_load(path.read_text(encoding="utf-8"))
        contexts = _stranger_contexts(list(_on(doc)))
        for job_name, job in doc["jobs"].items():
            if any(evaluate(job.get("if", True), ctx) is not False for ctx in contexts):
                reachable.append((path.name, job_name, _runs_on(job)))
    assert all(_hosted(runs_on) for _, _, runs_on in reachable), reachable
    names = {(w, j) for w, j, _ in reachable}
    assert {("ci.yml", "check-fork"), ("ci.yml", "journey"), ("security-scan.yml", "gitleaks")} <= names
    assert ("ci.yml", "check") not in names


SHA = "a" * 40


def _flow(job: str, *, on: str = "pull_request:\n    branches: [master]") -> str:
    return f"name: fixture\non:\n  {on}\njobs:\n{job}"


GOOD = f"""  quick:
    runs-on: ubuntu-latest
    permissions:
      contents: read
    steps:
      - uses: actions/checkout@{SHA} # v7
        with:
          persist-credentials: false
      - env:
          EVENT: ${{{{ github.event_name }}}}
        run: echo "$EVENT"
"""


def test_the_fixed_twin_passes():
    assert violations("fixture.yml", _flow(GOOD)) == []


def test_an_action_pinned_by_a_tag_is_refused():
    got = violations("fixture.yml", _flow(GOOD.replace(f"checkout@{SHA} # v7", "checkout@v7")))
    assert len(got) == 1 and "unpinned" in got[0]


def test_a_job_without_permissions_is_refused():
    got = violations("fixture.yml", _flow(GOOD.replace("    permissions:\n      contents: read\n", "")))
    assert got == ["fixture.yml:quick: no `permissions:`"]


def test_a_checkout_that_persists_the_token_is_refused_unless_allow_listed(monkeypatch):
    broken = _flow(GOOD.replace("        with:\n          persist-credentials: false\n", ""))
    assert violations("fixture.yml", broken) == ["fixture.yml:quick: a checkout without `persist-credentials: false`"]
    assert violations("fixture.yml", _flow(GOOD.replace("persist-credentials: false", "persist-credentials: true")))
    monkeypatch.setitem(ALLOWED_PERSIST, ("fixture.yml", "quick"), "it pushes")
    assert violations("fixture.yml", broken) == []


@pytest.mark.parametrize("expr", ["github.event.pull_request.title", "github.run_id", "inputs.ref"])
def test_an_expression_inside_a_run_is_refused(expr):
    broken = GOOD.replace('run: echo "$EVENT"', f'run: echo "${{{{ {expr} }}}}"')
    got = violations("fixture.yml", _flow(broken))
    assert len(got) == 1 and "interpolated into `run:`" in got[0]


#: A hosted default with a self-hosted fallback behind a repository variable: not a hosted label, and a fork's PR sees the variable.
SELF_HOSTED = """${{ vars.RUNNERS != 'hosted' && 'ubuntu-latest' || fromJSON('["self-hosted","linux"]') }}"""


@pytest.mark.parametrize("runs_on", ["[self-hosted, linux, x64, custom]", "custom", SELF_HOSTED])
@pytest.mark.parametrize("on", ["pull_request:\n    branches: [master]", "pull_request_target:\n    types: [labeled]"])
def test_a_job_that_may_be_self_hosted_and_a_forks_event_can_start_is_refused(runs_on, on):
    """The hosted default in the expression does not make it hosted: the variable is the repository's, and a fork's PR reads it."""
    broken = GOOD.replace("runs-on: ubuntu-latest", f"runs-on: {runs_on}")
    got = violations("fixture.yml", _flow(broken, on=on))
    assert len(got) == 1 and "a stranger's" in got[0]


@pytest.mark.parametrize("cond", [
    "github.actor != 'dependabot[bot]'",                                         # the old ci.yml `check`: a fork passes it
    "github.event_name != 'pull_request' || needs.kick.outputs.start == 'true'",  # an unknown may be anything
    "always()",
    "github.event.pull_request.head.repo.full_name == github.repository || always()",
])
def test_an_if_a_fork_can_satisfy_is_refused(cond):
    broken = GOOD.replace("runs-on: ubuntu-latest", f'if: "{cond}"\n    runs-on: [self-hosted]')
    assert len(violations("fixture.yml", _flow(broken))) == 1


@pytest.mark.parametrize("cond", [
    "github.event_name != 'pull_request' || (github.event.pull_request.head.repo.full_name == github.repository"
    " && github.actor != 'dependabot[bot]')",
    "!cancelled() && needs.kick.outputs.start == 'true' && (github.event_name != 'pull_request'"
    " || github.event.pull_request.head.repo.full_name == github.repository)",
    "always() && github.event_name == 'schedule'",
    "${{ github.event_name == 'workflow_dispatch' }}",
])
def test_an_if_no_fork_can_satisfy_passes(cond):
    fixed = GOOD.replace("runs-on: ubuntu-latest", f'if: "{cond}"\n    runs-on: [self-hosted]')
    assert violations("fixture.yml", _flow(fixed)) == []


def test_the_workflows_expression_is_not_a_hosted_label_and_a_literal_one_is():
    assert not _hosted(SELF_HOSTED) and _hosted("ubuntu-latest")
    fixed = GOOD.replace("runs-on: ubuntu-latest", f"runs-on: {SELF_HOSTED}")
    assert violations("fixture.yml", _flow(fixed, on="schedule:\n    - cron: '0 0 * * *'")) == []   # no stranger's event, no condition needed
    assert len(violations("fixture.yml", _flow(fixed))) == 1


def test_a_self_hosted_job_on_no_pull_request_event_needs_no_fork_condition():
    fixed = GOOD.replace("runs-on: ubuntu-latest", "runs-on: [self-hosted]")
    assert violations("fixture.yml", _flow(fixed, on="workflow_dispatch:")) == []


def test_the_evaluator_reads_github_s_operators_and_refuses_what_it_cannot_parse():
    ctx = {"a": "X", "b": "x", "n": None}
    assert evaluate("a == b", ctx) is True                     # GitHub compares strings ignoring case
    assert evaluate("!(a != b) && !n", ctx) is True
    assert evaluate("unknown.value == 'x'", ctx) is UNKNOWN
    assert evaluate("false && unknown.value", ctx) is False and evaluate("true || unknown.value", ctx) is True
    with pytest.raises(ValueError):
        evaluate("a == ", ctx)


@pytest.mark.parametrize("cond", [
    "github.event.pull_request.draft == false",            # a stranger opens the PR as a draft, or not
    "github.event.pull_request.draft == true",
    "github.actor != 'stranger'",                           # the actor is the stranger's to choose
    "github.actor == 'dependabot[bot]'",                    # a fork's own Dependabot pushes the head
    "github.event.label.name == 'land'",                    # null on `opened`; a maintainer may add any label
    "github.event.label.name != 'land'",
])
def test_an_if_guarded_only_by_what_a_stranger_chooses_is_refused(cond):
    broken = GOOD.replace("runs-on: ubuntu-latest", f'if: "{cond}"\n    runs-on: [self-hosted]')
    assert len(violations("fixture.yml", _flow(broken))) == 1


@pytest.mark.parametrize("cond", [
    "(github.event_name == 'pull_request' && 'pr' || 'other') == 'pr'",   # the ternary gives an operand, not a boolean
    "(github.event.pull_request.draft || 'ready') == 'ready'",
    "github.event.pull_request.draft == ''",                              # GitHub casts across types: null == '' is true
    "github.event_name == 0",
])
def test_an_operand_or_a_cross_type_comparison_is_not_read_as_false(cond):
    broken = GOOD.replace("runs-on: ubuntu-latest", f'if: "{cond}"\n    runs-on: [self-hosted]')
    assert len(violations("fixture.yml", _flow(broken))) == 1


@pytest.mark.parametrize("on", ["issue_comment:\n    types: [created]", "workflow_run:\n    workflows: [ci]",
                                "issues:", "pull_request_review:", "pull_request_review_comment:",
                                "discussion_comment:", "fork:", "watch:"])
def test_a_self_hosted_job_a_strangers_other_event_can_start_is_refused(on):
    broken = GOOD.replace("runs-on: ubuntu-latest", "runs-on: [self-hosted]")
    got = violations("fixture.yml", _flow(broken, on=on))
    assert len(got) == 1 and "a stranger's" in got[0]
    assert violations("fixture.yml", _flow(GOOD, on=on)) == []   # the same job hosted is fine


@pytest.mark.parametrize("runs_on", ["ubuntu-custom", "self-hosted-mac"])
def test_a_label_that_only_looks_hosted_counts_as_self_hosted(runs_on):
    broken = GOOD.replace("runs-on: ubuntu-latest", f"runs-on: {runs_on}")
    assert len(violations("fixture.yml", _flow(broken))) == 1


def test_permissions_write_all_is_refused():
    broken = GOOD.replace("    permissions:\n      contents: read\n", "    permissions: write-all\n")
    assert violations("fixture.yml", _flow(broken)) == ["fixture.yml:quick: `permissions: write-all`"]


@pytest.mark.parametrize("ref", ["${{ github.event.pull_request.head.sha }}", "${{ github.head_ref }}",
                                 "refs/pull/${{ github.event.number }}/merge",
                                 "${{ github.event.pull_request.merge_commit_sha }}",
                                 "${{ format('refs/pull/{0}/head', github.event.pull_request.number) }}"])
def test_a_pull_request_target_job_that_checks_out_the_prs_head_is_refused(ref):
    broken = GOOD.replace("          persist-credentials: false\n", f"          persist-credentials: false\n          ref: {ref}\n")
    on = "pull_request_target:\n    types: [labeled]"
    assert violations("fixture.yml", _flow(broken, on=on)) == ["fixture.yml:quick: a stranger-triggered job checks out the PR's head"]
    assert violations("fixture.yml", _flow(GOOD.replace("persist-credentials: false", "persist-credentials: false\n          ref: master"), on=on)) == []


def test_an_expression_inside_a_github_script_is_refused():
    script = (f"      - uses: actions/github-script@{SHA} # v8\n        with:\n"
              "          script: console.log('${{ github.event.pull_request.title }}')\n")
    got = violations("fixture.yml", _flow(GOOD + script))
    assert len(got) == 1 and "interpolated into `script:`" in got[0]


@pytest.mark.parametrize("cond", [
    "github.repository == 'acme/openassist'",                                   # true in that repository, for a fork too
    "github.event.pull_request.head.repo.full_name != 'stranger/openassist'",
    "github.event.pull_request.head.repo.full_name == 'owner/openassist'",
])
def test_a_repository_name_compared_with_a_literal_proves_no_same_repo_pr(cond):
    broken = GOOD.replace("runs-on: ubuntu-latest", f'if: "{cond}"\n    runs-on: [self-hosted]')
    assert len(violations("fixture.yml", _flow(broken))) == 1


def test_a_workflow_run_job_that_checks_out_the_runs_head_is_refused():
    broken = GOOD.replace("          persist-credentials: false\n",
                          "          persist-credentials: false\n          ref: ${{ github.event.workflow_run.head_sha }}\n")
    got = violations("fixture.yml", _flow(broken, on="workflow_run:\n    workflows: [ci]"))
    assert got == ["fixture.yml:quick: a stranger-triggered job checks out the PR's head"]
