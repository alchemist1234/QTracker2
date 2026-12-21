from src.util.action_state import compute_action_availability


def test_actions_disabled_without_video():
    state = compute_action_availability(
        has_video=False, has_particles=False, has_result=False, has_frames=False
    )
    assert not state.analyze
    assert not state.compute
    assert not state.export_video
    assert not state.show_result


def test_actions_depend_on_state():
    state = compute_action_availability(
        has_video=True, has_particles=True, has_result=True, has_frames=True
    )
    assert state.analyze and state.compute and state.export_video and state.show_result

    state = compute_action_availability(
        has_video=True, has_particles=False, has_result=False, has_frames=False
    )
    assert state.analyze
    assert not state.compute
    assert not state.export_video
    assert not state.show_result
