"""Worker entry point: python -m app.worker

Step 2 will claim jobs with SELECT ... FOR UPDATE SKIP LOCKED.
"""
import time


def main() -> None:
    print("worker started (no jobs implemented yet)")
    while True:
        time.sleep(5)


if __name__ == "__main__":
    main()
