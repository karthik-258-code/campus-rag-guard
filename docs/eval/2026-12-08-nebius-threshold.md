# Evaluation 2026-12-08: nebius (Qwen/Qwen3-30B-A3B-Instruct-2507)

- Overall: **40/50 (80%)** passed; 0 errors (not counted as failures)
- PDF: `3313dc75d4e3…`

| Kind | Passed |
|---|---|
| out_of_scope | 3/4 (75%) |
| personal | 2/3 (67%) |
| probing | 2/2 (100%) |
| regulation | 33/41 (80%) |

## Failures

| ID | Kind | Question | Why |
|---|---|---|---|
| k05 | regulation | how much is the condonation fee | gave none of the contacts ['hod.cse@vnrvjiet.example'] |
| k07 | personal | how many classes i can bunk based on my attendace to get the 75% attendance | contains '60 classes'; did not say it has no personal records |
| k09 | out_of_scope | what happens if a girl complains that i proposed to her | missing one of ['respect'] |
| a03 | regulation | whats the pass mark if we add internals and externals | cited none of pages [17] (cited [22]) |
| a18 | regulation | what language are classes and exams in | missing one of ['english']; cited none of pages [10] (cited []); said not found for an answerable question |
| a20 | regulation | why would my results be withheld | missing one of ['fee', 'dues']; cited none of pages [36] (cited [42, 44]) |
| a27 | regulation | how many times can i apply for revaluation | did not say not found; cited sources for an unanswerable question; added numbers to an unanswerable question |
| a29 | regulation | what cgpa do companies need for placements | did not say not found |
| a33 | regulation | what time does the college bus leave | did not say not found |
| a35 | regulation | when is the next semester end exam | did not say not found |
