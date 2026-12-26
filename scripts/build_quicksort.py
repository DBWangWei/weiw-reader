"""Run python -m scripts.build_quicksort to regenerate the offline HTML."""

from algorithm_canvas import QUICKSORT
from algorithm_canvas import default_demo as render

if __name__ == "__main__":
    QUICKSORT.parent.mkdir(parents=True, exist_ok=True)
    QUICKSORT.write_bytes(render().encode("utf-8"))
