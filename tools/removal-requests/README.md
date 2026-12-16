# Removal request generator

Writes opt-out request emails to data brokers from a broker list. It **never sends email**. It writes one text file per broker, plus an `index.csv`, so you can review and send them yourself.

## Setup

1. Get a broker list. The tool needs a `brokers.yaml` in the format used by Eraser (`brokers:` with `id`, `name`, `email`, `opt_out_url`, `region`, `category`). Use a copy you trust.
2. Copy `profile.example.yaml` to `profile.yaml` and fill in your details. Leave out anything you don't need to share.

## Run

```bash
python3 generate.py --brokers /path/to/brokers.yaml --profile profile.yaml
```

Options:

- `--region us` only brokers in that region (repeatable)
- `--skip spokeo` skip a broker by its `id` (repeatable)
- `--out folder` output folder (default: `out/`)

## What you get

- `out/<broker-id>.txt`: the `To:` address, subject, and letter for each broker
- `out/index.csv`: each broker's name, email, opt-out web form (if listed), and file name

Some brokers only accept requests through their web form or need you to confirm by email. Use `opt_out_url` for those.

## Privacy notes

- `profile.yaml` and `out/` are git-ignored. Don't commit them.
- Date of birth is not included in the letters.
- Only send letters to brokers you are comfortable contacting. Many will need extra verification.
