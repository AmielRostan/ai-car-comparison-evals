# Source reconciliation

Written on 27 December 2026. It describes the state before any human decision on a mapping. The review screen shows the current counts.

## Result

- No claim changed status. 155 claims were read: 53 are imported and pending, 102 are quarantined.
- 11 source mappings are proposed for the 5 sheets that print no model year. They cover all 8 columns of those sheets.
- 3 proposals rest on a page that states the year. The other 8 need evidence that only a person can get.
- If the 3 are approved, 38 more claims become available for review.
- The assistant still answers only about the Tiguan Allspace 2018 and the Taos 2023.

## Proposals with a stated year

Each quote was checked against the page. All of the supporting pages are press, not Honda or Ford, so no confidence is high.

| Mapping | Claims | Confidence | Evidence that states the year | Main doubt |
| --- | --- | --- | --- | --- |
| Honda Accord EXL V6 → 2017 | 12 | medium | [16 Válvulas](https://www.16valvulas.com.ar/el-nuevo-honda-accord-2017-llega-a-la-argentina/): "El nuevo Honda Accord 2017 llega a la Argentina". [Parabrisas](https://parabrisas.perfil.com/noticias/noticias/2016-10-24-el-nuevo-honda-accord-ya-esta-en-la-argentina.phtml): "El Honda Accord 2017 sale a la venta" | [Monkey Motor](https://www.monkeymotor.net/2016/10/honda-argentina-accord.html) titles the same car "Honda Accord (2016)" |
| Honda CR-V EXT AWD → 2018 | 13 | medium | [16 Válvulas](https://www.16valvulas.com.ar/lanzamiento-nueva-honda-cr-v-en-argentina-us-57-200/): "La CR-V 2018 mide 4.586 mm. de largo". [Monkey Motor](https://www.monkeymotor.net/2018/03/honda-cr-v-2018-precio-motor.html): "Honda CR-V (2018)" | The first article gives 4586 mm of length and 1657 mm of height; the sheet prints 4571 and 1689 |
| Ford Kuga TITANIUM → 2018 | 13 | low | [Monkey Motor](https://www.monkeymotor.net/2018/05/ficha-tecnica-ford-kuga-titanium-2018.html): "Ficha Técnica: Ford Kuga Titanium (2018)", with the same figures as the sheet | One source only, and the sheet is from December 2016 |

A year in the title of a Monkey Motor page may be the year of publication. The reviewer has to judge that.

## Proposals without a stated year

The server refuses to approve these unless the reviewer gives the address and the exact words of a page that states the year.

| Mapping | Claims | What was found | What to open in a browser |
| --- | --- | --- | --- |
| Ford Kuga SEL → 2017 | 13 | Launch article and tests, none with a model year | [Ford sheet, November 2017](https://www.ford.com.ar/content/dam/Ford/website-assets/latam/ar/nameplate/Nuevo-Kuga/pdf/far-nuevo-kuga-ficha-tecnica.pdf) |
| Ford Kuga SEL AWD → 2017 | 13 | Same | Same |
| Ford Kuga TITANIUM → 2017 | 13, the same as for 2018 | Same | Same |
| Volkswagen Passat Highline → 2017 | 9 | Four articles, none with a model year | [Autoblog: "Lanzamiento: Volkswagen Passat 2017"](https://autoblog.com.ar/lanzamiento-volkswagen-passat-2017/), title seen only in search results |
| Ford Territory SEL → 2020 or 2021 | 14 | Launch articles, none with a model year | [Ford sheet, July 2022](https://www.ford.com.ar/content/dam/Ford/website-assets/latam/ar/nameplate/territory/brochure/far-ficha-tecnica-territory-julio-2022.pdf) |
| Ford Territory TITANIUM → 2020 or 2021 | 14 | Also a test of January 2022 with the same power, size and boot | Same |

Kuga TITANIUM and both Territory columns have two proposals each. Only one year per column can be approved at a time.

## Claims still quarantined

| Reason | Claims |
| --- | --- |
| The sheet prints no model year: Accord 12, CR-V EXT 13, Kuga 39, Passat 9, Territory 28 | 101 |
| CR-V LX 2016 boot, 1000 litres: the sheet does not say how it was measured | 1 |

The CR-V boot value has no mapping, because its year is known. It stays out until a source explains the measurement.

## Claims available for review

"Together" counts values that can be verified in one batch. The others have a conflict, a note, or were read from a picture, and need their own decision.

| Variant | Pending | Together | One by one |
| --- | --- | --- | --- |
| Honda CR-V 2016 LX 2WD | 11 | 10 | 1 |
| Chevrolet Captiva 2018 LS 2.4N FWD MT | 14 | 9 | 5 |
| Chevrolet Captiva 2018 LT 2.4N AWD MT | 14 | 9 | 5 |
| Chevrolet Captiva 2018 LTZ 2.2D AWD AT | 14 | 9 | 5 |
| Volkswagen Taos 2023, three trims (contradictory displacement) | 6 | 0 | 6 |
| **Now** | **59** | **37** | **22** |
| Honda Accord 2017 EXL V6, after approval | 12 | 9 | 3 |
| Honda CR-V 2018 EXT AWD, after approval | 13 | 8 | 5 |
| Ford Kuga 2018 TITANIUM, after approval | 13 | 9 | 4 |

## How to complete the review

1. From `backend/`, run `python -m app.reviewers "Your name"` to get a token. This replaces an earlier token of the same name.
2. Start the backend and the frontend, open **Evidence review** and sign in.
3. Under **Values**, choose CR-V, then Captiva. Open the page, tick the values that match and choose **Compare and verify selected**. Decide the rest one by one.
4. Under **Source mappings**, decide on the Accord, the CR-V EXT and the Kuga TITANIUM 2018. Then verify their values as in step 3.
5. For the other mappings, open the pages listed above. If one states the model year, enter its address and exact words, then approve.

[Reviewing evidence](../../docs/review.md) explains each action and how to reverse it.

## Gaps that need outside research

| Model | Missing |
| --- | --- |
| Volkswagen Vento GLI | Any manufacturer sheet for 2016 to 2018 |
| Toyota RAV4 | A sheet with engine and size. The one held is a picture that lists equipment only |
| Chevrolet Tracker | A sheet for 2022 or 2023. `chevrolet.com.ar` refuses automated visits |
| Ford Kuga | The sheets of November 2017 and 2019, to know which years share the figures |
| Ford Territory | The sheet of July 2022, to settle 2021 and 2022 |
| Volkswagen Passat | Size and boot volume, which the sheet does not give |
| Honda CR-V LX | How the 1000 litres were measured, and whether 2017 cars are the same |

The first three have no claims at all. The assistant cannot compare all eleven models until those sheets are found and read.

## Sites not read

`ford.com.ar`, `autoblog.com.ar` and `seminuevos.com` refused automated visits, and a Territory sheet of 2023 on `forcor.com.ar` no longer exists. None was retried or worked around. Pages seen only as search results are marked "Not read" and do not count as evidence.
