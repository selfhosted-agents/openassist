-- What became of a tool call: ran, failed, refused, sent_back, held, parked, skipped or loaded (`core/outcome.py`).
--
-- Written once, when the call is recorded (`Event`, and the audit fold when the gateway's line moves a row), and read by every
-- screen and count that used to derive it again from `allowed` and `status`. NULL on a row that is no tool call. The backfill is
-- `core.outcome.of` as it stands here: a status that names a wait or a send-back wins over `allowed` (a held or parked call writes
-- `allowed = 0` too) or a refusal (`denied`), then `allowed = 0` is a refusal, then `error` a failure; a row with no decision is what its status says.
ALTER TABLE events ADD COLUMN outcome TEXT;

UPDATE events SET outcome = CASE
  WHEN status = 'loaded' THEN 'loaded'
  WHEN status = 'parked' THEN 'parked'
  WHEN status = 'needs_approval' THEN 'held'
  WHEN status = 'challenged' THEN 'sent_back'
  WHEN status = 'denied' THEN 'refused'
  WHEN status = 'skipped' THEN 'skipped'
  WHEN allowed = 0 THEN 'refused'
  WHEN status = 'error' THEN 'failed'
  ELSE 'ran' END
WHERE kind = 'tool_call';
