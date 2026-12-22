# Bench results · Essais sur puce

| Marking | Operation | Limits |
| --- | --- | --- |
| X2816AP | Two matching 2 KiB reads at 5 V | No write trial |
| MBM2764-30 | Two matching 8 KiB reads after Z17 repair | Old ADRET HEX duplicates A3 low |
| 24LC128, 24C02C, 24C32WP | Read and program | Tested samples only |
| 93C46WB | Read and program ×8 and ×16 | Check organisation pin |
| 74LS138, 4020, 40194 | Logic vectors | No timing qualification |
| NEC D4364C-20L | 16 patterns, 131072 bytes checked, no errors | Destructive, 2 s powered hold, no speed test |

Results obtained during development. The packaged beta has not been qualified on USB.
