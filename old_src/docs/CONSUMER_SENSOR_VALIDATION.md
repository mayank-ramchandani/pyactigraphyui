# Consumer wearable sensor and coverage audit

This release was tested locally on the two supplied original export structures
and synthetic fixtures. The source bundle contains no participant archives or
native sensor values. These are availability checks, not clinical validation.

## Coverage using UTC

| Export | Activity grid minutes | Direct observed activity minutes | Days ≥960 observed activity minutes |
|---|---:|---:|---:|
| Garmin (Nov 6 15:19–Nov 15 07:12 UTC) | 12,474 | 2,801 | 0 |
| Fitbit (Nov 4 18:10–Dec 3 21:42 UTC) | 41,973 | 27,457 | 16 |

During the same 12,474 minute Garmin interval, Fitbit contains 9,805 observed
activity minutes; both devices have observed activity at 2,709 of those
minutes. Garmin bounded reconstruction provides 6,654 total available minutes
(3,853 inferred) and two qualifying UTC dates. UTC−05:00 gives 15 Fitbit
qualifying dates and zero observed or reconstructed Garmin qualifying dates.

Garmin monitors may record wrist intensity only when binary motion state
changes (especially non-step minutes); silence is ambiguous. No zero filling
or unrestricted forward fill was added. Heart-rate and respiration coverage
do not prove activity measurements exist and do not constitute wear time.

## Additional sensor availability (UTC)

| Vendor | Stream | Valid distinct timestamps | Minutes containing samples |
|---|---|---:|---:|
| Garmin | HR | 7,663 | 7,663 |
| Garmin | Stress estimate | 7,909 | 7,909 |
| Garmin | Respiration | 8,548 | 8,548 |
| Fitbit | HR | 638,436 | 23,595 |
| Fitbit | Reported RMSSD | 1,602 | 1,602 |
| Fitbit | Reported HRV SD | 1,602 | 1,602 (constant zero; flag) |
| Fitbit | SpO2 | 9,251 | 9,251 |
| Fitbit | Temperature | 39,552 | 39,552 |
| Fitbit | Nightly HRV RMSSD | 18 summaries | not minute data |
| Fitbit | Nightly respiratory rate | 11 summaries | not minute data |
| Fitbit | Nightly skin temperature | 18 summaries | not minute data |
| Fitbit | Daily SpO2 | 19 summaries | not minute data |

Garmin FIT contains 12,424 stress and 12,422 respiration messages, but negative
status/invalid fields are not valid samples. Other unknown messages are not
decoded by guesswork. No recognised standard beat-to-beat interval messages
were found in the Garmin FIT inventory. Fitbit has vendor RMSSD, not raw
intervals. Neither archive supplies a validated raw HRV waveform to this
converter.

Pipeline verification: synthetic fixtures exercise missingness, conflicting
duplicate timestamps, minute aggregation, nightly records, valid zero stress
and invalid signed FIT values, background upload and artifact download.
The shared server preparation function successfully converted both real
exports and produced the sensor ZIPs; archive integrity was checked. Existing
consumer activity tests and JS utility tests passed. Python 3.9 grammar
compatibility checked; actual Python 3.9 Docker execution, full React build,
live Azure deployment, firmware-level Garmin mapping accuracy and physiological
agreement have not been verified in this environment. Native sensor analyses
are independent of Step 9 and do not apply participant-specific activity masks.
