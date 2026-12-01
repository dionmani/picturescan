"""Start PictureScan with: .venv/Scripts/python run.py, then open http://localhost:8000"""
import uvicorn

from app import config

if __name__ == "__main__":
    print(f"PictureScan running at http://localhost:{config.APP_PORT}")
    uvicorn.run("app.main:app", host=config.APP_HOST, port=config.APP_PORT)
