# Strategy game

Think you can out-call the pit wall? Commit a strategy before lights out, react
to the race as it happens, and get scored against what the driver actually did.

## 1 — Commit a plan

Press <span class="pitwall-key">g</span> during a replay. A four-step wizard
walks you through driver, tyre compounds, pit laps, and a predicted finishing
position. Nothing starts until you commit — the replay is gated on your plan.

<figure class="pitwall-shot" markdown>
![The strategy game wizard at the predicted-finish step, with the plan summary line below](../assets/game-wizard.svg)
</figure>

## 2 — Race the race

As laps tick by, pit-window prompts fire one lap before each planned stop:

```
Pit window — planned stop at lap 16: [1] pit now · [2] stay out
```

Answer with <span class="pitwall-key">1</span> or
<span class="pitwall-key">2</span>. When the driver actually pits, the event
line shows the lap of the stop, and your planned lap if it is at most one lap away.

## 3 — Get scored

At the end of the window the score panel breaks it down: tyre-compound matches,
pit-lap accuracy, decision quality, and finishing-position prediction.

<figure class="pitwall-shot" markdown>
![The strategy game score panel: final score with tyres, pit laps, decisions and finish component lines](../assets/game-score.svg)
</figure>

| Component | Scoring |
| --- | --- |
| Tyres | +10 per matching compound, −5 per stint-count miss |
| Pit laps | +10 exact, +5 one lap off |
| Decisions | +5 when your call matched reality, −5 when it didn't |
| Finish | +10 exact, +5 within two places |

### One stop, two laps

One pit stop can show two different laps, because OpenF1 records stops in two lists:

- **Pit event.** It has the lap that OpenF1 gives to the stop. The event line
  shows this lap, and **Decisions** uses it. A pit event at most one lap from your
  planned lap counts as the planned stop.
- **Stint.** It ends with the last lap on the old tyres. **Pit laps** uses this lap.

The two laps can differ by one, and this depends on the recording. In the demo,
the pit event has the lap after the last lap of the stint.

To see both laps, start `pitwall --demo`, press <span class="pitwall-key">g</span>,
and commit this plan: driver NOR, tyres INTERMEDIATE, MEDIUM, MEDIUM, pit laps 1
and 15, finish P14. The demo has no lap of NOR before lap 15. So only the second
stop gets a prompt, and this prompt comes on lap 15.

The event line gives lap 15 to the second stop:

```
NOR pitted — lap 15 (planned lap 15).
```

The score gives lap 14 to the same stop. So your plan is one lap off there, and
this stop gets +5 and not +10:

```
Pit laps: +15 (planned 1, 15 · actual 1, 14)
```

The demo is a part of a race, and only NOR and PER have a pit event in it. For
another driver, the call `[1] pit now` does not match, also when **Pit laps** shows
the stop.
