# Qwen4-Max through Chat Completions

`qwen4-max-vendor-chat` uses the sampling settings from
`vendor_sampling/qwen4-max-vendor` with `alicloud_chat: true`. Its requests go
through Alibaba's Chat Completions endpoint instead of the Responses API.

With frames, the Chat Completions route uses JSON mode and includes the schema
in the prompt. The Responses route also supplies the schema through
`text.format`. Treat the routes as distinct experiment configurations and
retain their configuration hashes when comparing results.
