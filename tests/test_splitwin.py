import pytest
import mobile.splitwin as mod

CASES = [
    ("spw_available_width", (1,)),
    ("spw_container_reflow", (1,)),
    ("spw_keyboard_avoid", (1,)),
    ("spw_mode_reset", (1,)),
    ("spw_player_rebuild", (1,)),
    ("spw_breakpoint", (1,)),
    ("load_splitwin", (1,)),
    ("build_splitwin", (1,)),
    ("render_splitwin", (1,)),
    ("validate_splitwin", (1,)),
    ("metrics_splitwin", (1,)),
    ("audit_splitwin", (1,)),
    ("fallback_splitwin", (1,)),
    ("determinism_splitwin", (1,)),
    ("replay_splitwin", (1,)),
]

@pytest.mark.parametrize("fn_name,args", CASES)
def test_contract(fn_name, args):
    fn = getattr(mod, fn_name)
    assert fn(*args) is not None
