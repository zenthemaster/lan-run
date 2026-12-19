# lan-run

Run a job on whichever of your computers has the most free memory.

You have an old laptop, a desktop and maybe a small server. Your main computer is busy. `lan-run` asks them all for their free memory, picks one, copies your files there, runs the job and brings the results back. It is one Python file and it uses the ssh you already have. For example:

```
$ python lan_run.py status
windows-pc         9.8 GB memory free      210 GB disk free
old-macbook        5.4 GB memory free       84 GB disk free
linux-box           no answer
```

## Set up

1. Make sure `ssh NAME` works without a password for each computer.
2. Copy `hosts.example.json` to `hosts.json` and use the same names.

| Field | Meaning |
|---|---|
| `os` | `windows`, `mac` or `linux` |
| `reserve_gb` | memory that must stay free |
| `max_need_gb` | the largest job this computer accepts |

You need Python 3.11 or newer on your own computer. The others need only an ssh server and bash. On Windows that is Git Bash. Set `"bash"` if it is not in the usual place.

## Use

```
python lan_run.py run --need 2 --in project --get report.txt -- "cd project && make test > ../report.txt"
```

| Option | Meaning |
|---|---|
| `--need 2` | memory the job needs, in GB |
| `--in PATH` | file or folder to copy there. Repeat it for more |
| `--get NAME` | result to copy back. Leave it out to get every new file |
| `--dest DIR` | where the results go |
| `--host NAME` | use one computer only |
| `--wait-min 60` | how long to wait for room |
| `--keep` | keep the job folder |

The exit code is the exit code of your job. If a job fails, its folder stays on the other computer so you can look at it.

## Limits

- Two jobs started at the same moment can pick the same computer.
- There is no queue and no login system. Use it only with computers and people you trust.
- If the connection drops, the job may stop.

## Tests

```
python -m unittest tests.test_lan_run
```

## Licence

MIT. See [LICENSE](LICENSE).
