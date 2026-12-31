"""The numbers the agent and hostd must read the same, as a leaf both import (`hostd` already reads
`core.config`).

One copy, so the agent never asks hostd to wait longer than hostd will.
"""

from __future__ import annotations

__all__ = ["FIRST_WORD_WAIT_CEILING_S", "IMAGE_BYTES_MAX", "IMAGE_TOKENS_BY_MODEL", "IMAGE_TOKENS_MAX", "IMAGE_TYPES",
           "image_tokens_max"]

#: The longest a call is ever waited on for its first byte, seconds; hostd caps `X-OA-Wait-S` here
#: (`hostd.routes.forward.MAX_WAIT_S`). The agent's first-word deadline (`core.inference.sdk.Deadline`) stops
#: here too, so a silent model fails as slow, where the chain can fall through. About 84,000 prompt tokens at
#: `core.inference.model.PREFILL_TOKENS_PER_S`.
FIRST_WORD_WAIT_CEILING_S = 900.0

#: The image types a chat message may carry, and so the only ones hostd relays (`hostd/wire_shape.py`): what both wires take.
IMAGE_TYPES = ("image/png", "image/jpeg", "image/gif", "image/webp")

#: The largest image a message keeps, in bytes: 3.75 MiB, so its base64 is at most 5 MiB, Anthropic's limit (which counts the
#: encoded string). The door and the composer refuse a bigger one (`core.sessions.images`, `Attach.tsx`).
IMAGE_BYTES_MAX = 5 * 1024 * 1024 * 3 // 4

#: What hostd reserves one image at, in input tokens, for any model `IMAGE_TOKENS_BY_MODEL` does not name: above what
#: either wire bills for one at the detail hostd forwards (it sends no `detail`). Anthropic scales an image to about 1,600,
#: or about 4,800 at a 2,576 px edge; OpenAI's patch models stop at 2,500 patches times a multiplier up to 2.46 (nano);
#: its tile models at a base plus 8 tiles of 512 px (gpt-4o: 1,445). Its base64 is not counted as text
#: (`hostd.routes.forward._hold`).
IMAGE_TOKENS_MAX = 6_200

#: The models that bill an image above `IMAGE_TOKENS_MAX`, by a name the model id contains: gpt-4o-mini is a tile model
#: at 2,833 plus 5,667 a tile, so 48,169 for 8 tiles.
IMAGE_TOKENS_BY_MODEL = {"gpt-4o-mini": 48_200}


def image_tokens_max(model: str) -> int:
    """The input tokens one image is reserved at for `model`: never below what that model bills for one."""
    return max((tokens for name, tokens in IMAGE_TOKENS_BY_MODEL.items() if name in model), default=IMAGE_TOKENS_MAX)
