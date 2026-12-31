"""The score of the retrieval eval."""


def hit_at_k(found: list[str], expected: list[str], k: int = 3) -> bool:
    """Whether one of the expected papers is among the first k results.

    found:    the paper of each result, best first; a paper can be there more than once
    expected: the papers that answer the question; one of them is enough
    """
    # TODO(human): Efe writes this, see test_hit_at_k in test_knowledge.py
    raise NotImplementedError
