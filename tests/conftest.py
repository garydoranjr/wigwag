import pytest


class Clock:
    """A clock the test moves by hand. Call it for the current Unix time."""

    def __init__(self, start=1_800_000_000):
        self.t = float(start)
        self.sleeps = []

    def __call__(self):
        return self.t

    def advance(self, seconds):
        self.t += seconds

    async def sleep(self, seconds):
        """Stands in for asyncio.sleep: records the wait and moves time on at once."""
        import asyncio
        self.sleeps.append(seconds)
        self.t += seconds
        await asyncio.sleep(0)


@pytest.fixture
def clock():
    return Clock()


@pytest.fixture
def home(tmp_path, monkeypatch):
    """A throwaway settings folder, so tests never touch ~/.config/wigwag."""
    monkeypatch.setenv("WIGWAG_HOME", str(tmp_path / "wigwag-home"))
    return tmp_path / "wigwag-home"
