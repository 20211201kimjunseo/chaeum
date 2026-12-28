"""문항 배점. 따로 정하지 않은 문항은 5점이고, 서술형은 채점 기준의 점수를 더한 값이 배점이다."""
BASE = 5


def of(item: dict) -> int:
    rubric = sum(r["points"] for r in item.get("rubric") or []) if item["type"] == "essay" else 0
    return rubric or item.get("points") or BASE


def put(item: dict, points: int) -> None:
    """배점을 정한다. 서술형은 채점 기준의 점수를 같은 비율로 나누어 합이 배점과 같게 한다."""
    item["points"] = points
    rubric = item.get("rubric") or []
    total = sum(r["points"] for r in rubric)
    if item["type"] != "essay" or not rubric or total == points:
        return
    exact = [points * (r["points"] / total if total else 1 / len(rubric)) for r in rubric]
    share = [int(x) for x in exact]
    for i in sorted(range(len(rubric)), key=lambda i: share[i] - exact[i])[:points - sum(share)]:
        share[i] += 1
    for r, n in zip(rubric, share):
        r["points"] = n
