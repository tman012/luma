"""Run the Luma voice service.

Environment:
  LUMA_MCP_URL            Luma MCP server (default http://192.168.1.62:8765/mcp)
  LUMA_VOICE_MODEL_DIR    Parakeet model folder (default /models/parakeet)
  LUMA_VOICE_KEY          shared secret Luma's backend sends as X-Voice-Key
  LUMA_VOICE_DEFAULT_ROOM room to play in when none is said (else Luma asks)
  LUMA_VOICE_HOST/PORT    listen address (default 0.0.0.0:8766)
  LUMA_VOICE_THREADS      CPU threads for speech recognition (default 6)
"""

from __future__ import annotations

import logging
import os
import sys

import uvicorn

from .app import McpLink, create_app
from .asr import Transcriber
from .brain import Brain


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(levelname)s %(message)s")
    key = os.environ.get("LUMA_VOICE_KEY", "").strip()
    if not key:
        sys.exit("LUMA_VOICE_KEY is required (Luma's backend sends it as X-Voice-Key).")
    link = McpLink(os.environ.get("LUMA_MCP_URL", "http://192.168.1.62:8765/mcp"))
    brain = Brain(link.call, default_room=os.environ.get("LUMA_VOICE_DEFAULT_ROOM", "").strip())
    transcriber = Transcriber(os.environ.get("LUMA_VOICE_MODEL_DIR", "/models/parakeet"),
                              threads=int(os.environ.get("LUMA_VOICE_THREADS", "6")))
    app = create_app(brain=brain, transcriber=transcriber, link=link, voice_key=key)
    uvicorn.run(app, host=os.environ.get("LUMA_VOICE_HOST", "0.0.0.0"),
                port=int(os.environ.get("LUMA_VOICE_PORT", "8766")), log_level="info")


if __name__ == "__main__":
    main()
