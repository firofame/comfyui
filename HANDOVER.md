# Handover

ComfyUI on Modal with a persistent model volume and proxy auth.

## Decisions (why)

- Proxy auth is required on the endpoint, so the public Modal URL isn't open to anyone.
- Dangling model symlinks are relinked on start, because volume paths can change between runs.
- README sections for features that did not exist were removed rather than built.

## Rejected options

- None recorded yet. Add them here as they come up.
