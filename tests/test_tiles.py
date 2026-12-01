from stridewise import svg, tiles


def test_tank_level_maps_thresholds():
    assert tiles.tank_level(0) == 100
    assert tiles.tank_level(2.5) == 60
    assert tiles.tank_level(4.5) == 40
    assert tiles.tank_level(12) == 0
    assert tiles.tank_level(None) is None
    # a reported illness caps the tank even when sensors look fine
    assert tiles.tank_level(0.2, "possible") < 50


def test_glow_rules():
    assert tiles.glow_level(95, 90) == "good"       # healthy and improved
    assert tiles.glow_level(93, 99) == "good"       # small dip stays green
    assert tiles.glow_level(80, 95) == "warning"    # real drop since yesterday
    assert tiles.glow_level(70, 95) == "critical"   # big drop
    assert tiles.glow_level(45, 40) == "critical"   # below half is always red
    assert tiles.glow_level(55, None) == "warning"  # watch zone


def test_gauge_svg_has_both_needles():
    out = svg.fuel_gauge(80, 90)
    assert out.count('class="needle') == 2 and "Yesterday 90%" in out
