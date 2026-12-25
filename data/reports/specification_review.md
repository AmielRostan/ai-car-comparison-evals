# Specification review

Generated from the database by `python -m app.ingestion`. Do not edit by hand.

Imported values are **pending human review** (`review_status = 'unreviewed'`). The importer never marks anything as verified.

- Documented values: 84 (84 pending, 0 verified, 0 rejected)
- Missing fields: 45

## Comparison

⏳ pending human review · ✅ verified · ❌ rejected · *missing* = the document does not give it

| Specification | Volkswagen Tiguan Allspace 2018 Trendline | Volkswagen Tiguan Allspace 2018 Comfortline | Volkswagen Tiguan Allspace 2018 Highline | Volkswagen Taos 2023 Comfortline AT | Volkswagen Taos 2023 Highline AT | Volkswagen Taos 2023 Highline Bi Tono |
| --- | --- | --- | --- | --- | --- | --- |
| Power | 150 CV ⏳ | 220 CV ⏳ | 220 CV ⏳ | 150 CV ⏳ | 150 CV ⏳ | 150 CV ⏳ |
| Torque | 250.1 Nm ⏳ | 319.7 Nm ⏳ | 319.7 Nm ⏳ | 250 Nm ⏳ | 250 Nm ⏳ | 250 Nm ⏳ |
| Torque range | 1500-3500 rpm ⏳ | 1500-3940 rpm ⏳ | 1500-3940 rpm ⏳ | 1400-3800 rpm ⏳ | 1400-3800 rpm ⏳ | 1400-3800 rpm ⏳ |
| Engine name | missing | missing | missing | 250 TSI ⏳ | 250 TSI ⏳ | 250 TSI ⏳ |
| Displacement | 1395 cm³ ⏳ | 1984 cm³ ⏳ | 1984 cm³ ⏳ | 1398 cm³ ⏳ / 1395 cm³ ⏳ | 1398 cm³ ⏳ / 1395 cm³ ⏳ | 1398 cm³ ⏳ / 1395 cm³ ⏳ |
| Cylinders | 4 cylinders ⏳ | 4 cylinders ⏳ | 4 cylinders ⏳ | 4 cylinders ⏳ | 4 cylinders ⏳ | 4 cylinders ⏳ |
| Fuel | petrol ⏳ | petrol ⏳ | petrol ⏳ | petrol ⏳ | petrol ⏳ | petrol ⏳ |
| Transmission | DSG, 6-speed ⏳ | DSG, 7-speed ⏳ | DSG, 7-speed ⏳ | Tiptronic, 6-speed ⏳ | Tiptronic, 6-speed ⏳ | Tiptronic, 6-speed ⏳ |
| Drivetrain | 4MOTION not available ⏳ | all-wheel drive (4MOTION) ⏳ | all-wheel drive (4MOTION) ⏳ | missing | missing | missing |
| 0-100 km/h | 9.5 s ⏳ | 6.8 s ⏳ | 6.8 s ⏳ | missing | missing | missing |
| Top speed | 200 km/h ⏳ | 223 km/h ⏳ | 223 km/h ⏳ | missing | missing | missing |
| Length | missing | missing | missing | 4468 mm ⏳ | 4468 mm ⏳ | 4468 mm ⏳ |
| Width | missing | missing | missing | 1841 mm ⏳ | 1841 mm ⏳ | 1841 mm ⏳ |
| Height | missing | missing | missing | 1624 mm ⏳ | 1624 mm ⏳ | 1624 mm ⏳ |
| Wheelbase | missing | missing | missing | 2681 mm ⏳ | 2681 mm ⏳ | 2681 mm ⏳ |
| Seats | missing | missing | missing | missing | missing | missing |
| Third row | yes ⏳ | yes ⏳ | yes ⏳ | missing | missing | missing |
| Luggage capacity | missing | missing | missing | 498 l ⏳ | 498 l ⏳ | 498 l ⏳ |
| Consumption, combined | missing | missing | missing | 7.5 L/100km ⏳ | 7.5 L/100km ⏳ | 7.5 L/100km ⏳ |
| Consumption, urban | missing | missing | missing | 9.9 L/100km ⏳ | 9.9 L/100km ⏳ | 9.9 L/100km ⏳ |
| Consumption, extra-urban | missing | missing | missing | 6 L/100km ⏳ | 6 L/100km ⏳ | 6 L/100km ⏳ |

## tiguan_allspace_2018.pdf

- Title: Ficha técnica Tiguan Allspace MY18
- Source URL: https://www.megautos.com/wp-content/uploads/2017/11/Ficha-Tecnica-Tiguan-Allspace.pdf
- Captured: 2026-12-24
- SHA-256: `9c0a578318f8d5aedd1df1e2c2c8217a07f1933245cd6ff87e0817d2d9ce48f5`
- Source review: ⏳ pending

### Variants

| Model | Year | Engine | Transmission | Trim | Market | Status |
| --- | --- | --- | --- | --- | --- | --- |
| Volkswagen Tiguan Allspace | 2018 | 1.395 cm³, 150 CV | DSG (6) | Trendline | AR | ⏳ pending |
| Volkswagen Tiguan Allspace | 2018 | 1.984 cm³, 220 CV | DSG (7) | Comfortline | AR | ⏳ pending |
| Volkswagen Tiguan Allspace | 2018 | 1.984 cm³, 220 CV | DSG (7) | Highline | AR | ⏳ pending |

### Check first

- Model year 2018 comes from 'MY18' in the PDF title metadata. It is not printed on the page.
- The page does not name a market. Argentina was stated by the project owner.
- The generation is not stated.
- The source link is a copy on a press site (megautos.com), byte-identical to this file. No copy on Volkswagen's own site was found.

| Field | Trims | Value | Page | Why |
| --- | --- | --- | --- | --- |
| Drivetrain | Trendline | 4MOTION not available | 1 | The sheet only says whether 4MOTION is fitted. Where it is not, the driven axle is not stated. |
| Drivetrain | Comfortline, Highline | all-wheel drive (4MOTION) | 1 | The sheet only says whether 4MOTION is fitted. Where it is not, the driven axle is not stated. |

### Extracted values

| Field | Trims | Normalized | Printed | Page | Excerpt | Method | Status |
| --- | --- | --- | --- | --- | --- | --- | --- |
| Power | Trendline | 150 CV | 150 CV | 1 | Potencia (CV): 150 | PDF text | ⏳ pending |
| Power | Comfortline, Highline | 220 CV | 220 CV | 1 | Potencia (CV): 220 | PDF text | ⏳ pending |
| Torque | Trendline | 250.1 Nm | 25,5 kgfm | 1 | Torque (Kgfm/rpm): 25,5 / 1.500-3.500 | PDF text | ⏳ pending |
| Torque | Comfortline, Highline | 319.7 Nm | 32,6 kgfm | 1 | Torque (Kgfm/rpm): 32,6 / 1.500 - 3.940 | PDF text | ⏳ pending |
| Torque range | Trendline | 1500-3500 rpm | 1.500-3.500 rpm | 1 | Torque (Kgfm/rpm): 25,5 / 1.500-3.500 | PDF text | ⏳ pending |
| Torque range | Comfortline, Highline | 1500-3940 rpm | 1.500 - 3.940 rpm | 1 | Torque (Kgfm/rpm): 32,6 / 1.500 - 3.940 | PDF text | ⏳ pending |
| Displacement | Trendline | 1395 cm³ | 1.395 cm³ | 1 | Cilindrada (Cm³): 1.395 | PDF text | ⏳ pending |
| Displacement | Comfortline, Highline | 1984 cm³ | 1.984 cm³ | 1 | Cilindrada (Cm³): 1.984 | PDF text | ⏳ pending |
| Cylinders | Trendline, Comfortline, Highline | 4 cylinders | 4 | 1 | Cilindros: 4 | PDF text | ⏳ pending |
| Fuel | Trendline, Comfortline, Highline | petrol | Nafta | 1 | Combustible: Nafta | PDF text | ⏳ pending |
| Transmission | Trendline | DSG, 6-speed | DSG (6) | 1 | Transmisión: DSG (6) | PDF text | ⏳ pending |
| Transmission | Comfortline, Highline | DSG, 7-speed | DSG (7) | 1 | Transmisión: DSG (7) | PDF text | ⏳ pending |
| Drivetrain | Trendline | 4MOTION not available | - | 1 | Traccion integral 4MOTION: - | PDF text | ⏳ pending |
| Drivetrain | Comfortline, Highline | all-wheel drive (4MOTION) | x | 1 | Traccion integral 4MOTION: x | PDF text | ⏳ pending |
| 0-100 km/h | Trendline | 9.5 s | 9,5 seg. | 1 | Aceleración 0-100km/h (seg.): 9,5 | PDF text | ⏳ pending |
| 0-100 km/h | Comfortline, Highline | 6.8 s | 6,8 seg. | 1 | Aceleración 0-100km/h (seg.): 6,8 | PDF text | ⏳ pending |
| Top speed | Trendline | 200 km/h | 200 km/h | 1 | Velocidad máxima (km/h): 200 | PDF text | ⏳ pending |
| Top speed | Comfortline, Highline | 223 km/h | 223 km/h | 1 | Velocidad máxima (km/h): 223 | PDF text | ⏳ pending |
| Third row | Trendline, Comfortline, Highline | yes | x | 1 | Tercera fila de asientos: x | PDF text | ⏳ pending |

### Missing fields

| Field | Trims | Reason |
| --- | --- | --- |
| Engine name | Trendline, Comfortline, Highline | The sheet gives displacement only; it never prints a name such as 'TSI'. |
| Length | Trendline, Comfortline, Highline | Not stated in this document. |
| Width | Trendline, Comfortline, Highline | Not stated in this document. |
| Height | Trendline, Comfortline, Highline | Not stated in this document. |
| Wheelbase | Trendline, Comfortline, Highline | Not stated in this document. |
| Seats | Trendline, Comfortline, Highline | The sheet lists a third row of seats but never a seat count, so none is recorded. |
| Luggage capacity | Trendline, Comfortline, Highline | Not stated in this document. |
| Consumption, combined | Trendline, Comfortline, Highline | Not stated in this document. |
| Consumption, urban | Trendline, Comfortline, Highline | Not stated in this document. |
| Consumption, extra-urban | Trendline, Comfortline, Highline | Not stated in this document. |

## taos_2023.pdf

- Title: Taos - MY23 - Equipamiento y Especificaciones Técnicas
- Source URL: https://www.volkswagen.com.ar/idhub/content/dam/onehub_pkw/importers/ar/modelos/taos/flyer-especificaciones-t%C3%A9cnicas/Flyer_Taos_MY23.pdf
- Captured: 2026-12-24
- SHA-256: `b5ee39e6f213034bf65a846c4d312f4963879667354b08009d37a8d405219fc2`
- Source review: ⏳ pending

### Variants

| Model | Year | Engine | Transmission | Trim | Market | Status |
| --- | --- | --- | --- | --- | --- | --- |
| Volkswagen Taos | 2023 | 250 TSI, 150 CV | Tiptronic de 6 velocidades | Comfortline AT | AR | ⏳ pending |
| Volkswagen Taos | 2023 | 250 TSI, 150 CV | Tiptronic de 6 velocidades | Highline AT | AR | ⏳ pending |
| Volkswagen Taos | 2023 | 250 TSI, 150 CV | Tiptronic de 6 velocidades | Highline Bi Tono | AR | ⏳ pending |

### Check first

- Page 2 contains superseded text layers hidden from the reader, including a 'Hero' trim and a May 2021 print date. Only visible text (November 2022) is used.
- The page 3 energy label is a picture. It names the model 'TAOS' without a trim; its values are applied to all three trims because they share one engine and gearbox.
- The generation is not stated.

| Field | Trims | Value | Page | Why |
| --- | --- | --- | --- | --- |
| Displacement | Comfortline AT, Highline AT, Highline Bi Tono | 1398 cm³ | 2 | Conflict inside the PDF: the page 2 table prints 1.398 cm³, the page 3 energy label prints 1.395 cm³. Both are recorded; at most one can be verified. |
| Displacement | Comfortline AT, Highline AT, Highline Bi Tono | 1395 cm³ | 3 | Conflict inside the PDF: the page 2 table prints 1.398 cm³, the page 3 energy label prints 1.395 cm³. Both are recorded; at most one can be verified. Transcribed by an AI assistant from a picture, not parsed. The label names no trim. Check it against the page. |
| Fuel | Comfortline AT, Highline AT, Highline Bi Tono | petrol | 3 | Transcribed by an AI assistant from a picture, not parsed. The label names no trim. Check it against the page. |
| Width | Comfortline AT, Highline AT, Highline Bi Tono | 1841 mm | 2 | The sheet does not say whether mirrors are included. |
| Luggage capacity | Comfortline AT, Highline AT, Highline Bi Tono | 498 l | 2 | The sheet does not say how it was measured or with which seat position. |
| Consumption, combined | Comfortline AT, Highline AT, Highline Bi Tono | 7.5 L/100km | 3 | Transcribed by an AI assistant from a picture, not parsed. The label names no trim. Check it against the page. |
| Consumption, urban | Comfortline AT, Highline AT, Highline Bi Tono | 9.9 L/100km | 3 | Transcribed by an AI assistant from a picture, not parsed. The label names no trim. Check it against the page. |
| Consumption, extra-urban | Comfortline AT, Highline AT, Highline Bi Tono | 6 L/100km | 3 | Transcribed by an AI assistant from a picture, not parsed. The label names no trim. Check it against the page. |

### Extracted values

| Field | Trims | Normalized | Printed | Page | Excerpt | Method | Status |
| --- | --- | --- | --- | --- | --- | --- | --- |
| Power | Comfortline AT, Highline AT, Highline Bi Tono | 150 CV | 150 CV | 2 | Potencia (CV): 150 | PDF text | ⏳ pending |
| Torque | Comfortline AT, Highline AT, Highline Bi Tono | 250 Nm | 250 Nm | 2 | Torque máximo (Nm/rpm): 250 Nm a 1.400 - 3.800 rpm | PDF text | ⏳ pending |
| Torque range | Comfortline AT, Highline AT, Highline Bi Tono | 1400-3800 rpm | 1.400 - 3.800 rpm | 2 | Torque máximo (Nm/rpm): 250 Nm a 1.400 - 3.800 rpm | PDF text | ⏳ pending |
| Engine name | Comfortline AT, Highline AT, Highline Bi Tono | 250 TSI | 250 TSI | 2 | Motor: 250 TSI | PDF text | ⏳ pending |
| Displacement | Comfortline AT, Highline AT, Highline Bi Tono | 1398 cm³ | 1.398 cm³ | 2 | Cilindrada (cm³): 1.398 | PDF text | ⏳ pending |
| Displacement | Comfortline AT, Highline AT, Highline Bi Tono | 1395 cm³ | 1.395 cm³ | 3 | Cilindrada del motor: 1.395 | read from picture | ⏳ pending |
| Cylinders | Comfortline AT, Highline AT, Highline Bi Tono | 4 cylinders | 4 cilindros | 2 | Cilindros: 4 cilindros | PDF text | ⏳ pending |
| Fuel | Comfortline AT, Highline AT, Highline Bi Tono | petrol | Nafta | 3 | Tipo de combustible: Nafta | read from picture | ⏳ pending |
| Transmission | Comfortline AT, Highline AT, Highline Bi Tono | Tiptronic, 6-speed | Tiptronic de 6 velocidades | 2 | Caja de cambios: Tiptronic de 6 velocidades | PDF text | ⏳ pending |
| Length | Comfortline AT, Highline AT, Highline Bi Tono | 4468 mm | 4.468 mm | 2 | Largo (mm): 4.468 | PDF text | ⏳ pending |
| Width | Comfortline AT, Highline AT, Highline Bi Tono | 1841 mm | 1.841 mm | 2 | Ancho (mm): 1.841 | PDF text | ⏳ pending |
| Height | Comfortline AT, Highline AT, Highline Bi Tono | 1624 mm | 1.624 mm | 2 | Alto (mm): 1.624 | PDF text | ⏳ pending |
| Wheelbase | Comfortline AT, Highline AT, Highline Bi Tono | 2681 mm | 2.681 mm | 2 | Distancia entre ejes (mm): 2.681 | PDF text | ⏳ pending |
| Luggage capacity | Comfortline AT, Highline AT, Highline Bi Tono | 498 l | 498 l | 2 | Compartimento de carga (l): 498 | PDF text | ⏳ pending |
| Consumption, combined | Comfortline AT, Highline AT, Highline Bi Tono | 7.5 L/100km | 7,5 L/100km | 3 | Ciclo mixto (L/100km): 7,5 | read from picture | ⏳ pending |
| Consumption, urban | Comfortline AT, Highline AT, Highline Bi Tono | 9.9 L/100km | 9,9 L/100km | 3 | Ciclo urbano (L/100km): 9,9 | read from picture | ⏳ pending |
| Consumption, extra-urban | Comfortline AT, Highline AT, Highline Bi Tono | 6 L/100km | 6 L/100km | 3 | Ciclo extraurbano (L/100km): 6 | read from picture | ⏳ pending |

### Missing fields

| Field | Trims | Reason |
| --- | --- | --- |
| Drivetrain | Comfortline AT, Highline AT, Highline Bi Tono | Not stated in this document. |
| 0-100 km/h | Comfortline AT, Highline AT, Highline Bi Tono | Not stated in this document. |
| Top speed | Comfortline AT, Highline AT, Highline Bi Tono | Not stated in this document. |
| Seats | Comfortline AT, Highline AT, Highline Bi Tono | Not stated in this document. |
| Third row | Comfortline AT, Highline AT, Highline Bi Tono | Not stated in this document. |
