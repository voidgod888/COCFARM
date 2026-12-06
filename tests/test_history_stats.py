"""The attack history's stars, damage and searches, and the History page's averages."""

from datetime import datetime

from farmbot import history
from farmbot.history import AttackRecord
from farmbot.tasks.search import Loot

OLD_HEADER = ("time,target_gold,target_elixir,target_dark,gold_before,elixir_before,dark_before,"
              "gained_gold,gained_elixir,gained_dark\r\n")


def record(minute: int, stars=None, damage=None, searches=None, gained=(100, 200, 3)) -> AttackRecord:
    before = Loot(1000, 1000, 10)
    after = Loot(before.gold + gained[0], before.elixir + gained[1], before.dark + gained[2])
    return AttackRecord(datetime(2026, 11, 20, 10, minute), Loot(500_000, 400_000, 2_000), before, after,
                        searches=searches, stars=stars, damage=damage)


def test_new_columns_round_trip(tmp_path):
    path = tmp_path / "attacks.csv"
    history.append(path, record(0, stars=2, damage=74, searches=12))
    history.append(path, record(5))  # nothing read: the cells stay empty
    rows = history.read_all(path)
    assert (rows[0].stars, rows[0].damage, rows[0].searches) == (2, 74, 12)
    assert (rows[1].stars, rows[1].damage, rows[1].searches) == (None, None, None)
    assert rows[0].gained == Loot(100, 200, 3)


def test_old_file_gets_the_new_header_and_keeps_its_lines(tmp_path):
    path = tmp_path / "attacks.csv"
    old_line = "2026-10-13T20:18:27,2046576,2024365,29146,4661392,4294478,20528,1,2,3\r\n"
    path.write_bytes((OLD_HEADER + old_line).encode())
    history.append(path, record(0, stars=3, damage=100, searches=4))
    text = path.read_bytes().decode()
    assert text.splitlines()[0] == ",".join(history.COLUMNS)
    assert old_line in text
    old, new = history.read_all(path)
    assert old.gained == Loot(1, 2, 3) and old.stars is None
    assert (new.stars, new.damage, new.searches) == (3, 100, 4)


def test_someone_elses_csv_is_left_alone(tmp_path):
    path = tmp_path / "attacks.csv"
    path.write_text("a,b,c\n1,2,3\n", encoding="utf-8")
    history.append(path, record(0))
    assert path.read_text(encoding="utf-8").startswith("a,b,c\n")


def test_summary_counts_wins_and_averages_only_what_was_read():
    rows = [history.Row(r.time, r.target, r.gained, r.searches, r.stars, r.damage) for r in (
        record(0, stars=2, damage=70, searches=10, gained=(100, 100, 0)),
        record(5, stars=0, damage=30, searches=20, gained=(300, 100, 2)),
        record(9),  # logged before stars were: counted as an attack, not a win or a loss
    )]
    s = history.summary(rows)
    assert (s.attacks, s.wins, s.losses) == (3, 1, 1)
    assert s.stars == 1.0 and s.damage == 50.0
    assert s.searches == 15.0 and s.total_searches == 30
    assert s.gained == Loot(167, 133, 2)


def test_summary_of_nothing():
    s = history.summary([])
    assert (s.attacks, s.wins, s.losses, s.total_searches) == (0, 0, 0, 0)
    assert s.stars is s.damage is s.gained is s.searches is None


def test_each_account_is_set_beside_the_others(tmp_path):
    path = tmp_path / "attacks.csv"
    for minute, who, stars in ((0, "Ava", 3), (5, "Ava", 1), (10, "Max", 0), (15, "", 2)):
        attack = record(minute, stars=stars, damage=stars * 30, searches=2)
        attack.account = who
        history.append(path, attack)
    rows = history.read_all(path)
    assert [r.account for r in rows] == ["Ava", "Ava", "Max", ""]
    standings = history.by_account(rows)  # (the one with no account: whose it was isn't known)
    assert [(s.account, s.summary.attacks) for s in standings] == [("Ava", 2), ("Max", 1)]
    ava = standings[0].summary
    assert ava.stars == 2 and ava.wins == 2 and ava.losses == 0


def test_star_distribution_and_daily_series_and_efficiency():
    from datetime import date

    assert history.star_distribution([]) == {0: 0, 1: 0, 2: 0, 3: 0}
    assert history.daily_series([], days=0) == []

    empty_eff = history.efficiency([])
    assert empty_eff["attacks"] == 0
    assert empty_eff["win_rate"] is None
    assert empty_eff["gold_per_search"] is None
    assert empty_eff["per_hour_gold"] is None

    r1 = history.Row(datetime(2026, 6, 1, 10, 0), Loot(1000, 1000, 100), Loot(600, 400, 20), searches=2, stars=3, damage=100, account="A")
    r2 = history.Row(datetime(2026, 6, 1, 10, 20), Loot(1000, 1000, 100), Loot(300, 200, 10), searches=4, stars=0, damage=40, account="A")
    r3 = history.Row(datetime(2026, 6, 3, 12, 0), Loot(500, 500, 50), None, searches=None, stars=None, damage=None, account="A")
    rows = [r1, r2, r3]

    assert history.star_distribution(rows) == {0: 1, 1: 0, 2: 0, 3: 1}
    series = history.daily_series(rows, days=3, today=date(2026, 6, 3))
    assert [d["date"] for d in series] == ["2026-06-01", "2026-06-02", "2026-06-03"]
    assert series[0]["attacks"] == 2 and series[0]["gold"] == 900 and series[0]["elixir"] == 600 and series[0]["dark"] == 30
    assert series[1]["attacks"] == 0 and series[1]["gold"] == 0
    assert series[2]["attacks"] == 1 and series[2]["gold"] == 0

    eff = history.efficiency(rows)
    assert eff["attacks"] == 3 and eff["wins"] == 1 and eff["losses"] == 1
    assert eff["gold_per_search"] == round(900 / 6)
    assert eff["elixir_per_search"] == round(600 / 6)
    assert eff["dark_per_search"] == round(30 / 6)
    assert eff["avg_gold"] == 450 and eff["per_hour_gold"] is not None


def test_concurrent_read_all_and_atomic_header_upgrade(tmp_path):
    import csv
    import threading

    path = tmp_path / "attacks.csv"
    old_cols = history.COLUMNS[:-2]
    with path.open("w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(old_cols)
        w.writerow(["2026-06-01T10:00:00", "100", "200", "10", "50", "60", "5", "40", "50", "2", "3"][:len(old_cols)])

    history.append(path, record(15, stars=2, damage=75, searches=4))
    with path.open(newline="", encoding="utf-8") as f:
        header = next(csv.reader(f))
    assert header == history.COLUMNS
    # Atomic replace must leave no stray temporary files behind.
    assert [p.name for p in tmp_path.iterdir()] == ["attacks.csv"]

    errors: list[BaseException] = []

    def reader() -> None:
        try:
            for _ in range(10):
                got = history.read_all(path)
                assert len(got) == 2
        except BaseException as exc:  # pragma: no cover
            errors.append(exc)

    threads = [threading.Thread(target=reader) for _ in range(6)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=10)
    assert not errors
