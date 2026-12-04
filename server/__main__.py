from .app import main

if __name__ == "__main__":   # the guard keeps a worker process from starting a second server
    raise SystemExit(main())
