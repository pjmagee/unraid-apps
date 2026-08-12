# Unraid templates

Community Applications templates for the containers in [`../containers`](../containers).

## Using them

Unraid Docker tab → **Add Container** → *Template repositories* → add:

```
https://github.com/pjmagee/unraid-apps
```

The templates then appear in the dropdown at the top of the Add Container page.

## What they are, and are not

Each template is a thin description of an image that is already published to GHCR. The
container is the product; the template just spares you typing twelve environment
variables into a form. If you use compose, ignore this directory entirely — the
`docker run` lines in each container's README are the same thing.

Two settings in here are **load-bearing and must not be "tidied"** by anyone adapting
these:

- `thermopro-ble` sets `<Network>host</Network>`. `AF_BLUETOOTH` sockets are scoped to
  the network namespace, so `hci*` devices do not exist in a bridge network. Switching
  it to bridge does not degrade it, it stops it working entirely.
- `npu-stt` sets `ZE_ENABLE_ALT_DRIVERS`. Blanking it makes OpenVINO report only `CPU`
  while every other symptom looks perfectly healthy — driver bound, firmware present,
  device node passed through. There is no error message pointing at it.

Both carry that warning in their `Description` so it survives being read in the UI
rather than here.

## Icons

Both use `https://github.com/<org>.png`, which is a permanent redirect to an
organisation avatar. That is deliberate: an Unraid icon is fetched by the **browser**
every time the Docker tab renders, nothing caches it, and a dead URL renders as a silent
blank tile with no warning. Avatar URLs cannot rot the way a path into a repository's
file tree can.
