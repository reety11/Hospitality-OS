import importlib


def test_import_cadence_engine_package() -> None:
    module = importlib.import_module("hospo_os.cadence_engine")
    assert module is not None
