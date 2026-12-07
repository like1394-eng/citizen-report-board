"""실행: python run.py  →  http://localhost:8080 에서 상황판 확인"""
import logging

import uvicorn

from app.config import load_config
from app.server import create_app

if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    cfg = load_config()
    uvicorn.run(create_app(cfg), host=cfg["server"]["host"], port=cfg["server"]["port"], log_level="info")
