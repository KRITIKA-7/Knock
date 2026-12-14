# Duplicate Detection and Resolution Report

## Executive Summary
- **Total Records Ingested**: 2462
- **Unique Normalized Companies**: 2448
- **Companies with Duplicate Records**: 14
- **Total Records in Duplicate Clusters**: 28

## Resolution Strategy
In venture and startup funding datasets, companies frequently appear multiple times because each record represents a distinct funding round or investment event in 2021 (e.g. Seed followed by Series A, or convertible note extension).

As mandated by data preservation principles:
1. **Zero Record Deletion**: Every original record is preserved intact with its respective round parameters, stage, and investors.
2. **Duplicate Tagging**: Each record is assigned `is_duplicate_name`, `duplicate_count`, and `normalized_name` attributes.
3. **Classification Consistency**: Multi-round companies are scored and evaluated across all their logged rounds to assess total capital raised and ongoing organizational growth.

## Top Duplicate Company Occurrences
| Company / Normalized Name | Recorded Events | Indices in Input Dataset |
| :--- | :---: | :--- |
| **Porter** (`porter`) | 2 rounds | [145, 1542] |
| **Apna** (`apna`) | 2 rounds | [218, 553] |
| **Atomberg** (`atomberg`) | 2 rounds | [635, 730] |
| **boAt** (`boat`) | 2 rounds | [896, 1000] |
| **KIWI** (`kiwi`) | 2 rounds | [957, 2124] |
| **Specific** (`specific`) | 2 rounds | [1039, 1627] |
| **Lark** (`lark`) | 2 rounds | [1058, 2127] |
| **Laminar** (`laminar`) | 2 rounds | [1110, 2240] |
| **.Wave** (`wave`) | 2 rounds | [1180, 1977] |
| **Contour** (`contour`) | 2 rounds | [1556, 1914] |
| **Corgi Labs** (`corgi`) | 2 rounds | [1850, 2383] |
| **Haystack** (`haystack`) | 2 rounds | [1877, 2099] |
| **Ekho** (`ekho`) | 2 rounds | [2017, 2227] |
| **Metal** (`metal`) | 2 rounds | [2255, 2398] |
