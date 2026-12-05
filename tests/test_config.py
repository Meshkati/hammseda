import pytest

from app.config import parse_goal_hours


def test_goal_hours_are_read_smallest_first():
    # when
    hours = parse_goal_hours("5, 1,30,15")
    # then
    assert hours == (1.0, 5.0, 15.0, 30.0)


def test_empty_goal_hours_mean_no_goal():
    # when
    hours = parse_goal_hours("")
    # then
    assert hours == ()


@pytest.mark.parametrize("value", ["0,5", "-1", "one"])
def test_goal_hours_that_are_not_positive_numbers_are_refused(value):
    # when / then
    with pytest.raises(ValueError):
        parse_goal_hours(value)
