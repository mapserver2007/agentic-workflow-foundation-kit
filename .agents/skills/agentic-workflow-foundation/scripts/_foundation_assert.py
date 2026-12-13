"""test_domain_docs_apply.py / test_domain_docs_gate.py 共通の検査ヘルパー（test_*.py にしない）。"""


def _assert(condition: bool, message: str) -> None:
    if not condition:
        raise AssertionError(message)


def _expect(exc_type: type, label: str, fn) -> Exception:
    try:
        fn()
    except exc_type as exc:
        return exc
    except Exception as exc:  # noqa: BLE001
        raise AssertionError(f"{label}: expected {exc_type.__name__}, got {type(exc).__name__}: {exc}") from exc
    raise AssertionError(f"{label}: {exc_type.__name__} was not raised")
