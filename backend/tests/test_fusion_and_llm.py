from backend.app.services.fusion import reciprocal_rank_fusion
from backend.app.services.llm import ThinkFilter, strip_thinking


def test_rrf_rewards_agreement():
    vector = ["a", "b", "c"]
    keyword = ["c", "a", "d"]
    fused = dict(reciprocal_rank_fusion([vector, keyword], k=60))
    # "a" is rank 1 + rank 2, "c" is rank 3 + rank 1 -> a > c > b, d
    order = [d for d, _ in reciprocal_rank_fusion([vector, keyword], k=60)]
    assert order[0] == "a"
    assert order.index("c") < order.index("b")
    assert abs(fused["a"] - (1 / 61 + 1 / 62)) < 1e-12


def test_rrf_handles_empty_and_duplicates():
    assert reciprocal_rank_fusion([[], []]) == []
    fused = dict(reciprocal_rank_fusion([["x", "x", "y"]], k=1))
    assert fused["x"] == 1 / 2  # duplicate in the same list counted once
    assert fused["y"] == 1 / 4


def test_strip_thinking():
    assert strip_thinking("<think>reasoning here</think>\nFinal answer") == "Final answer"
    assert strip_thinking("Answer <think>unfinished") == "Answer"


def test_think_filter_streaming_split_tags():
    f = ThinkFilter()
    tokens = ["<thi", "nk>secret ", "plan</th", "ink>Hello", " wor", "ld <", "b>"]
    out = "".join(f.feed(t) for t in tokens) + f.flush()
    assert out == "Hello world <b>"
