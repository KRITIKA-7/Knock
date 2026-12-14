# Duplicate Detection and Resolution Report

## Executive Summary
- **Total Records Ingested**: 1194
- **Unique Normalized Companies**: 1007
- **Companies with Duplicate Records**: 153
- **Total Records in Duplicate Clusters**: 340

## Resolution Strategy
In venture and startup funding datasets, companies frequently appear multiple times because each record represents a distinct funding round or investment event in 2021 (e.g. Seed followed by Series A, or convertible note extension).

As mandated by data preservation principles:
1. **Zero Record Deletion**: Every original record is preserved intact with its respective round parameters, stage, and investors.
2. **Duplicate Tagging**: Each record is assigned `is_duplicate_name`, `duplicate_count`, and `normalized_name` attributes.
3. **Classification Consistency**: Multi-round companies are scored and evaluated across all their logged rounds to assess total capital raised and ongoing organizational growth.

## Top Duplicate Company Occurrences
| Company / Normalized Name | Recorded Events | Indices in Input Dataset |
| :--- | :---: | :--- |
| **BharatPe** (`bharatpe`) | 8 rounds | [251, 486, 528, 850, 1074, 1136, 1142, 1182] |
| **BYJU'S** (`byjus`) | 5 rounds | [171, 733, 760, 865, 980] |
| **OYO** (`oyo`) | 4 rounds | [492, 627, 1020, 1186] |
| **Bizongo** (`bizongo`) | 3 rounds | [12, 65, 874] |
| **Jumbotail** (`jumbotail`) | 3 rounds | [74, 732, 1168] |
| **Captain Fresh** (`captainfresh`) | 3 rounds | [75, 598, 1031] |
| **Advantage Club** (`advantageclub`) | 3 rounds | [97, 446, 459] |
| **Spinny** (`spinny`) | 3 rounds | [156, 606, 943] |
| **Slice** (`slice`) | 3 rounds | [158, 560, 790] |
| **CoinSwitch Kuber** (`coinswitchkuber`) | 3 rounds | [179, 890, 1156] |
| **Ola Electric** (`olaelectric`) | 3 rounds | [193, 296, 630] |
| **Zetwerk** (`zetwerk`) | 3 rounds | [203, 463, 1100] |
| **CRED** (`cred`) | 3 rounds | [227, 929, 1175] |
| **Teachmint** (`teachmint`) | 3 rounds | [252, 681, 861] |
| **Siply** (`siply`) | 3 rounds | [257, 1086, 1151] |
| **Karbon Card** (`karboncard`) | 3 rounds | [303, 429, 820] |
| **Delhivery** (`delhivery`) | 3 rounds | [309, 415, 688] |
| **MPL** (`mpl`) | 3 rounds | [366, 1107, 1129] |
| **Apna** (`apna`) | 3 rounds | [372, 740, 1046] |
| **Bewakoof** (`bewakoof`) | 3 rounds | [438, 451, 984] |
| **Ruptok** (`ruptok`) | 3 rounds | [448, 461, 1120] |
| **infra.market** (`inframarket`) | 3 rounds | [553, 1052, 1158] |
| **DealShare** (`dealshare`) | 3 rounds | [680, 885, 1040] |
| **KreditBee** (`kreditbee`) | 3 rounds | [700, 990, 1058] |
| **MediBuddy** (`medibuddy`) | 3 rounds | [715, 1065, 1099] |
| **Northern Arc** (`northernarc`) | 3 rounds | [895, 1032, 1049] |
| **CollegeDekho** (`collegedekho`) | 2 rounds | [0, 427] |
| **Trinkerr** (`trinkerr`) | 2 rounds | [17, 31] |
| **Zorro** (`zorro`) | 2 rounds | [18, 32] |
| **Ultraviolette** (`ultraviolette`) | 2 rounds | [19, 33] |
