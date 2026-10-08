"""TPMS Studio entry point (also the frozen-app worker entry point)."""
import os
import sys


def main():
    os.environ["QT_API"] = "pyside6"
    os.environ["PYTHONUTF8"] = "1"
    if len(sys.argv) == 3 and sys.argv[1] in ('--multiple', '--batch-row'):
        if sys.stdout is None:
            sys.stdout = open(os.devnull, 'w')
        if sys.stderr is None:
            sys.stderr = open(os.devnull, 'w')
        from studio.batch_results import run_request, calculate_row
        (run_request if sys.argv[1] == '--multiple' else calculate_row)(sys.argv[2])
        return
    if len(sys.argv) >= 2 and sys.argv[1] == '--batch':
        if sys.stdout is None:
            sys.stdout = open(os.devnull, 'w')
        if sys.stderr is None:
            sys.stderr = open(os.devnull, 'w')
        sys.argv = [sys.argv[0], *sys.argv[2:]]
        from batch import main as run_batch
        run_batch()
        return
    if len(sys.argv) == 3 and sys.argv[1] == "--worker":
        # A windowed executable can have no console streams.
        if sys.stdout is None:
            sys.stdout = open(os.devnull, "w")
        if sys.stderr is None:
            sys.stderr = open(os.devnull, "w")
        from studio.worker import generate
        try:
            generate(sys.argv[2])
        except (Exception, SystemExit) as error:
            from pathlib import Path
            from studio.model import atomic_json
            import traceback
            message = ("Mesh validation failed. Try a higher resolution or revise the formula and density."
                       if isinstance(error, SystemExit) else str(error))
            atomic_json(Path(sys.argv[2]).parent / "error.json", {"message": message})
            traceback.print_exc()
            sys.exit(1)
        return
    from studio.window import run
    run()


if __name__ == "__main__":
    main()
