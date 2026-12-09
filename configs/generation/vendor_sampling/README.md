# Sampling variants

These configurations provide alternative sampling settings for comparison with
the corresponding model configurations one level up. They differ only in
`name` and sampling parameters; all other generation settings are unchanged.

| Configuration | temperature | top_p | top_k |
| --- | --- | --- | --- |
| gemini-robotics-er-2-vendor | 1.0 | — | — |
| grok-4-7-vendor | 0.7 | 0.95 | — |
| muse-wonder-vendor | 1.0 | 1.0 | — |
| qwen3-8-flash-vendor | 1.0 | 0.95 | 20 |
| qwen4-max-vendor | 1.0 | 0.95 | 20 |

Values in this table are the configured request settings. An omitted parameter
uses the provider default. A provider may ignore unsupported parameters;
these settings do not guarantee deterministic output or a particular decoding
strategy. Record the configuration hash with each result when comparing runs.
