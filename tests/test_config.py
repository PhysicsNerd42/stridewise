from stridewise.config import upgrade


def test_old_settings_files_are_upgraded():
    raw = upgrade({"goals": {"weight_lb": 175, "weight_loss_lb_per_week": 0.5},
                   "schedule": {"club_days": ["Tue", "Sat"]}})
    assert raw["units"] == "imperial"            # old files were imperial
    assert raw["goals"]["weight"] == 175 and raw["goals"]["weight_loss_per_week"] == 0.5
    assert raw["schedule"]["group_days"] == ["Tue", "Sat"] and "club_days" not in raw["schedule"]


def test_new_files_default_to_metric():
    assert upgrade({})["units"] == "metric"
