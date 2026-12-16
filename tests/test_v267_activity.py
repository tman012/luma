"""v267 Activity: Home ActivitySheet APIs stay reachable in minimal mode."""


def test_activity_remove_allowed_methods_only():
    path = '/api/downloads/remove/' + ('a' * 40)


