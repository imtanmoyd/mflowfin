import uvicorn

from moneytrail.web import app


if __name__ == "__main__":
    print("MoneyTrail is ready at http://127.0.0.1:8000")
    uvicorn.run(
        app,
        host="127.0.0.1",
        port=8000,
        access_log=False,
        log_level="warning",
    )
