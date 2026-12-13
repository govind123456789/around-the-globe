### What it measures

How exposed a country is to organised violence and political instability, as a score from 0 to 100. It answers one question: **how much structural and recent stress does the published data show?** It is a slow clock. Its inputs are annual datasets, so it is recalculated with each release, not continuously.

### What it does not do

- **It does not predict.** It describes exposure in the latest year with data. It is not a forecast and not travel, investment or security advice.
- **It does not use news.** No headline, sentiment or media-volume signal goes into the score, so a quiet news week cannot lower it and a loud one cannot raise it. Live headlines appear elsewhere on this site, labelled as unverified.
- **It does not react within days.** A coup or a ceasefire shows up only once the datasets catch up, typically months to a year later.
- **It does not score every country.** A country needs conflict data, the political-stability measure and at least one other measure. Territories under 100,000 people are left out. Countries that do not qualify are left unscored, not given a guess.

### How a score is built

1. Each measure is turned into a rate: deaths per 100,000 people (average of the last three years), World Bank governance scores (inverted so that higher means worse), and people displaced from the country per 1,000.
2. Conflict deaths and displacement are put on a log scale, so a few extreme cases do not flatten everyone else.
3. Each measure is scaled from 0 to 100 on one range pooled over every year since the index starts, so a score in 2018 can be compared with a score in 2024.
4. The scaled measures are combined with the published weights shown above. If a measure is missing, its weight is shared among the others, so a score is never pulled down by a gap.

There are no floors, caps or boosts. The score is the weighted average and nothing else, so any score can be taken apart by reading the component columns in the table below.

### Why these weights

The weights are a judgement, published so that you can disagree with them. Conflict deaths carry the most weight (40%) because organised violence is the clearest sign of acute stress. Political instability and rule of law capture how weak institutions are (25% and 15%). Displacement (20%) shows violence and collapse reaching ordinary people even when deaths are under-counted.

### How it differs from a real-time index

Other open projects score the same question on a fast clock. World Monitor's Country Instability Index (CII, [documentation](https://www.worldmonitor.app/blog/posts/country-instability-index-methodology-explained/)) is the closest example. It is a different tool, built for a different job:

| | This index | World Monitor CII (v8) |
| --- | --- | --- |
| Question | Exposure to conflict and instability, per the latest verified data | Acute stress right now |
| Cadence | Each data release | Continuous, with a 24-hour change |
| Coverage | Every country with enough data | 31 priority countries |
| Inputs | UCDP, World Bank governance, UNHCR | Event feeds, news, flights, outages, advisories, sanctions and more |
| Structure | One weighted average | 40% structural baseline plus 60% live signals, with bounded boosts and minimum scores in wars |
| Uses news | No | Yes |
| Bands | Under 25, 25–40, 40–55, 55+ | 0–30, 31–50, 51–65, 66–80, 81+ |

The two answer different questions, so their numbers should not be compared. We took one idea from that documentation: say plainly what the score does not do. We did not copy its weights, bands or data.

### Known limitations

- **Lag.** The newest conflict, displacement and governance figures describe the previous year or earlier.
- **Different years.** Governance scores are the latest in a three-year window, so values can describe different years.
- **Under-counting.** Deaths in organised violence are the ones recorded and verified. Where reporting is hard, the true toll is higher.
- **Judgement.** The weights are an editorial choice. The index shows exposure to organised violence and instability. It does not say who is responsible or how a situation will change.
