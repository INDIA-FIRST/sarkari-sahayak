"""Move every item waiting in data/review.json into data/exams.json.

Run only on the pull-request branch: merging that PR is what publishes the items.
"""
import json
import os

DATA = os.environ.get("DATA_DIR", os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "data"))


def main():
    with open(os.path.join(DATA, "review.json"), encoding="utf-8") as f:
        review = json.load(f)
    with open(os.path.join(DATA, "exams.json"), encoding="utf-8") as f:
        ex = json.load(f)
    for r in review["items"]:
        ex[r["bucket"]].insert(0, r["item"])
        ex["updated"] = r["added"] if r["added"] > ex.get("updated", "") else ex["updated"]
    print(f"moved {len(review['items'])} item(s)")
    review["items"] = []
    for name, obj in (("exams.json", ex), ("review.json", review)):
        with open(os.path.join(DATA, name), "w", encoding="utf-8") as f:
            json.dump(obj, f, ensure_ascii=False, indent=1)
            f.write("\n")


if __name__ == "__main__":
    main()
