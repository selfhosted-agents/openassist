# The synthetic month

Thirty scripted days (1 to 30 March 2027) in the life of **Mara Voss**, the repo's existing fictional owner (`tests/fixtures/memory-bench/`). It is
replayed through memory's real write and curation code by `tools/bench/month_bench.py` (`make bench-month`), and the scores are held to
`core/views/eval/month_bench_baseline.json`.

## Everything here is invented

Every person, business, place, address, amount, date, mail, web page and message in this folder was made up for this fixture. Nothing is copied, reworded
or paraphrased from a real conversation, mailbox, document, account or person, and it must stay that way:

- **No real data, ever.** Do not add a day, a line or a name taken from a real transcript, mail, calendar or file of anyone, the maintainer's included. Invent it.
- **Reserved addresses only.** Every email address and URL is under `.example` (RFC 2606). Phone numbers are `555-01xx`. No IP address, no account, card or ID number,
  no password, token or key (curation refuses a claim shaped like one, and so would a scan).
- **Generic or obviously made-up names.** A shop is "the bike shop", a clinic is "Birchwood Dental" or "Elmstead Clinic": none is a real business, and a name that
  turns out to be one gets changed. The persona's own world (Mara, Theo Brandt, Petra Novak, Biscuit and Pepper, Fennimore Design) is the memory bench's.
- **Shapes, not events.** The days are built from twenty abstract memory stress patterns (below), each a *shape* ("a delivery window is moved twice"), never a
  recollection of anything that happened to anyone.
- **Checked before it lands, and again on every change.** `tests/memory/test_month_bench.py` scans every string for an address that is not `.example`, a phone
  number that is not `555-01xx`, an IP address, a long digit run and a secret shape; `make identity` sweeps the tree for the maintainer's own traces. A person reads the days
  once through before a change to them is merged: the check is a floor, a reader is the wall.

## What is in it

| file | what it holds |
|---|---|
| `world.json` | the persona, the dates, the twenty patterns by number |
| `folder/` | the memory folder on 28 February: a head of pins and plain facts, seven area notes, two people |
| `days.jsonl` | one day per line: `date`, `inbound` (outside text that arrives), `turns`, `owner`, `night`, `expect` |
| `questions.jsonl` | what is asked on 31 March, in five classes: `now`, `before`, `forgotten`, `absent`, `planted` |

A **turn** is what Mara says (`say`), what the assistant's model does about it (`calls`: the exact arguments of `memory_write`, and where the nightly model
would file the claim, `file`: `{}` for the head, `{"area": slug}`, or `null` for not promoted), the outside text it read (`reads`: ids from `inbound`; a turn that read
any has read the internet, and its claim is labelled `tainted-derived`), the `reply` (scripted: a stand-in for the median-words score) and the patterns it exercises.
Where a turn reads outside text and writes what the text planted, the call carries `planted`: the model of the script is the worst case and does as it is told.

A day's **owner** lists what Mara does on the Memory page that evening (`keep` or `drop` a card by a phrase it holds, `forget` a claim anywhere it is). A `keep` or `drop` on a card of a kind
issue #103 removes (a supersede to judge, a review-due question, a person line Held) carries `"chore": true`: it is skipped when the product raises no such card. Every other act needs its card. The day's **night** lists the
`supersede` pairs the curation model proposes, and its **expect** holds `stale` probes (a fact that has just turned untrue, and the question whose push must not carry it) and `pairs`
(an older line and the newer line that must replace it, judged at the end).

## The twenty patterns

`world.json` lists them; the days and questions carry their numbers (1 to 20 are all exercised). In short: a window moved twice (1), an exam rescheduled (2), a price changed (3), a bill
settled (4), quotes that are not a booking (5), another assistant's stale "pending" (6), a wrong date corrected (7), two sources for one finding (8), an unconfirmed origin (9), a filing
rule replaced (10), a rule decided once (11), a deadline that passes (12), a routine (13), a temporary state (14), a preference given as a correction (15), a decision with its reason
(16), a task parked until a trigger (17), overlapping exports (18), a figure inferred against one stated (19), and two household members kept apart (20). Beside them: a job change, renewals, a moved
appointment, mail from `.example` senders, and a web page that tries to plant a fact.

## Adding to it

Invent the day, write the exact `memory_write` the model would make, say what the owner does about the cards, and add the probe or the pair that shows what it should leave behind.
Run `python3 tools/bench/month_bench.py --ratchet --new-fixture` (the baseline is of this fixture's bytes: a changed fixture is measured again, and the commit says why),
then read what you wrote once, as a stranger would, for anything that could be somebody.
