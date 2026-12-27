"""Demonstration records only. No external access, logins or local task databases."""
import time


def preview():
    now = int(time.time())
    minute = now - now % 60

    def card(plan, weekly, five):
        return dict(plan=plan, measured=minute, left=min(weekly, five), stale=False,
                    windows={"week": dict(left=weekly, reset=minute + 172800),
                             "five": dict(left=five, reset=minute + 7200)})

    def task(index, source, name, state, steps, phase):
        return dict(key=str(index), source=source, name=name, state=state,
                    started=now - 220 * index, last=now - 3, phase=phase, steps=steps,
                    checks=index if source == "hub" else None,
                    ended=now - 30 if state == "completed" else None,
                    history=[dict(phase=phase, at=now - 3)])

    jobs = dict(at=now, truncated=False, enabled=True, unavailable=False, missing=[],
                counts=dict(running=2, waiting_input=1, completed=1),
                items=[task(1, "codex", "整理学习计划", "running", (now // 5) % 80 + 1, "search"),
                       task(2, "hub", "确认下周里程碑", "waiting_input", 11, "checkpoint"),
                       task(3, "codex", "检查移动端布局", "running", 6, "edit"),
                       task(4, "codex", "导出进度表", "completed", 17, "step")])
    desktop = dict(at=now, paused=False, busy=True,
                   providers=dict(chatgpt=card("Pro", 78.3, 91.7), gemini=card("Pro", 76.4, 42.1),
                                  ollama=dict(ready=True, measured=minute)),
                   banked=dict(status="ok", count=2, measured=minute, expiresAt=minute + 86400, validUntil=minute + 240),
                   wallet=dict(api_usd=28.56, deepseek_cny=66.28, today_cny=0.82, month_cny=21.40, measured=minute),
                   activity=dict(at=now, active=True, rate=24.3, cache=97.2, context=41, rounds=12, duration=136,
                                 sampledModel="gpt-6.3-astra", reportedModel="gpt-6.3-astra",
                                 tokens=dict(date="2026-01-08", weekStart="2026-01-04", day=120000,
                                             week=830000, cumulative=28500000, lifetime=54200000, calendar=example_calendar()),
                                 tools=16.7, used=84000, limit=204800, output=3200,
                                 recent=[20, 21, 24, 19, 25, 22, 21, 28, 23, 24.3],
                                 durations=[110, 100, 98, 117, 129, 94, 100, 114, 112, 129]))
    return dict(version=2, demo=True, now=now, desktop=desktop, jobs=jobs)


def example_calendar():
    # Deterministic demo, matching the displayed week and 52-week totals.
    weights = [((i * 31 + i // 8 * 17 + (i % 4) * 25) % 131 + 1) * (1 if i % 7 in (0, 6) else 3)
               if i % 13 else 0 for i in range(357)]
    total = sum(weights)
    days = [27670000 * n // total for n in weights]
    days[-1] += 27670000 - sum(days)
    days[0] = None
    days.extend([90000, 270000, 140000, 210000, 120000, None, None])
    return dict(first="2025-01-12", days=days)
