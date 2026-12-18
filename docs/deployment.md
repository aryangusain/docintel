# Deployment (temporary AWS EC2)

Deploy, benchmark, run the official evaluation, record the demo, then tear everything down.
Placeholders: `<ip>` is the Elastic IP, `<domain>` the subdomain (for example
`docintel.example.com`), `<key.pem>` the SSH key.

Run the local commands from the repo root in Git Bash.

## 0. Before you start

- Create a billing alert first (AWS Budgets, email at a few dollars).
- Check that the Supabase project is not paused.
- **Stop the local backend and any local Docker stack** (`docker compose down`), and keep them
  stopped while EC2 runs. Both use one Supabase project, and a backend that starts marks every
  document still being indexed as failed.
- In Supabase, copy the **Session pooler** connection string (Connect, Session pooler). The direct
  host has only an IPv6 address, which Docker containers and a default VPC cannot reach.

## 1. Launch the instance

Region **eu-west-1**, the same as the database: from elsewhere, round trips dominate the latency.

| Setting | Value |
|---|---|
| Image | Ubuntu Server LTS, x86_64 |
| Type | t3.small (2 vCPU, 2 GB) |
| Disk | 20 GB gp3, delete on termination |
| Inbound | 22 from your IP only; 80 and 443 from anywhere |

Allocate an Elastic IP and associate it with the instance, so the DNS record stays valid after a
stop and start. It costs money while attached too, like every public IPv4 address.

```
ssh -i <key.pem> ubuntu@<ip>
```

If SSH times out later, your own IP address has probably changed: update the port 22 rule in the
security group.

On the instance, add 2 GB of swap (the image build needs it), then install Docker:

```
sudo fallocate -l 2G /swapfile && sudo chmod 600 /swapfile
sudo mkswap /swapfile && sudo swapon /swapfile
echo '/swapfile none swap sw 0 0' | sudo tee -a /etc/fstab
free -h

curl -fsSL https://get.docker.com | sudo sh
sudo usermod -aG docker ubuntu
exit    # log in again so the group applies
```

After logging in again, check `docker compose version` and `id -u`. The id must be 1000: the
backend container uses it to write to `eval/.cache`.

## 2. DNS

Create an **A record** for the subdomain: value `<ip>`, TTL 300. Add no AAAA record.
Wait until this returns the Elastic IP, and only then request a certificate (step 5):

```
nslookup <domain>
```

## 3. Code and settings

A git bundle carries the code and its history without putting GitHub credentials on the server.
Commit everything first, and use a commit that will stay in the repository's history: its SHA is
saved with the official evaluation.

```
# local
git bundle create docintel.bundle HEAD phase-5-deployment
scp -i <key.pem> docintel.bundle ubuntu@<ip>:
rm docintel.bundle

# instance
git clone -b phase-5-deployment docintel.bundle docintel && cd docintel
```

(Cloning from GitHub with a read-only deploy key works too.)

Create `.env` in the repo root by hand, readable only by you:

```
install -m 600 /dev/null .env
nano .env               # start from .env.example; DATABASE_URL is the Session pooler URL
chmod 600 .env && ls -l .env    # must show -rw-------
```

Compose expands `$` in this file, so put a value that contains `$` in single quotes. Never run
`docker compose config` without `--quiet`: it prints the secrets.

## 4. Start over HTTP

```
docker compose build
docker compose up -d
docker compose ps
```

"Healthy" only means the backend is serving. `/health` does not check the database or the models,
so check the logs:

```
docker compose logs backend | grep -E "error connecting|startup recovery failed|warm"
```

- Expected: `models warmed up` (the first start downloads about 150 MB) and nothing else.
- `error connecting` or `startup recovery failed`: the database is unreachable. Check that
  `DATABASE_URL` is the Session pooler URL.
- `model warm-up failed`: the download failed. Run `docker compose restart backend`.

Do not log in yet. The password itself goes from the browser straight to Supabase over HTTPS, but
over plain HTTP the session token sent to `/api` can be read on the way, and so can the page be
changed before it reaches you.

## 5. HTTPS

This section uses `docker-compose.prod.yml`, which adds port 443, the certificate volumes and a
certbot service. The HTTP stack from step 4 must be running: it answers the Let's Encrypt
challenge on port 80.

Add two lines to `.env`. The second makes every later `docker compose` command use both files:

```
DOMAIN=<domain>
COMPOSE_FILE=docker-compose.yml:docker-compose.prod.yml
```

Test with the staging server first, because failed real requests count against a rate limit:

```
DOMAIN=<domain>
docker compose run --rm certbot certonly --webroot -w /var/www/certbot -d "$DOMAIN" \
    --agree-tos --register-unsafely-without-email --staging
docker compose run --rm certbot delete --cert-name "$DOMAIN" --non-interactive
```

If that worked, request the real certificate and switch the stack to HTTPS:

```
docker compose run --rm certbot certonly --webroot -w /var/www/certbot -d "$DOMAIN" \
    --agree-tos --register-unsafely-without-email
docker compose up -d
curl -I http://<domain>     # a redirect to https
curl -I https://<domain>    # 200, with the security headers
```

There is no automatic renewal: a certificate lasts 90 days and this deployment a few. To renew by
hand:

```
docker compose run --rm certbot renew
docker compose exec web nginx -s reload
```

## 6. Supabase Auth and first login

In Supabase, Authentication, URL Configuration: set the Site URL to `https://<domain>` and add it
to the redirect URLs. Note the old values, to restore them at teardown.

Open `https://<domain>` and log in once. The document list must load: this is the real database
check. Ask one question and confirm that the answer streams and its citation opens.

## 7. Benchmarks

Do these before the official evaluation, so it runs with the final settings.

**Memory.** Run `docker stats` while an answer is streaming, and note the peak for `backend`.

**Reranker threads.** Compare the default with `RERANKER_THREADS=2`:

1. In the playground, run the same 10 questions and note the **Rerank** time of each. Every run
   counts against the account's daily quota.
2. Set `RERANKER_THREADS=2` in `.env`, then run `docker compose up -d backend` and wait for a new
   `models warmed up` line.
3. Repeat the same questions, compare the medians and keep the faster setting.

Decide on rerank latency only, never on golden scores.

## 8. Official evaluation

Copy the seven corpus files, which are not in git (hashes in `eval/sample_corpus/README.md`). Do
not copy that README: Windows line endings would make the checkout dirty.

```
# local
scp -i <key.pem> eval/sample_corpus/*.pdf eval/sample_corpus/*.docx \
    ubuntu@<ip>:docintel/eval/sample_corpus/
```

On the instance:

```
cd ~/docintel
sha256sum eval/sample_corpus/*.pdf eval/sample_corpus/*.docx
mkdir -p eval/.cache

git status --short      # must print nothing
export GIT_SHA=$(git rev-parse HEAD)
```

**Do not continue if `git status` prints anything.** The image contains no git, so the run saves
only `GIT_SHA`, and the Evaluation page shows "Git state not recorded". This check is the only
proof that the commit matches the code. The running images must also be built from that commit: run
`docker compose build` again if you changed the checkout after step 4.

The evaluation account must hold exactly the seven corpus files, all ready. `<uuid>` is its id
(Supabase, Authentication, Users).

Stop the backend, so the models are not in memory twice. The site answers 502 meanwhile.

```
docker compose stop backend

# retrieval: no Gemini calls
docker compose run --rm -v "$PWD/eval:/app/eval" -e GIT_SHA="$GIT_SHA" backend \
    python -m scripts.run_eval retrieval --user-id <uuid> \
    --corpus ../eval/sample_corpus --environment ec2

# answers: prints the planned Gemini calls and waits for y
docker compose run --rm -v "$PWD/eval:/app/eval" -e GIT_SHA="$GIT_SHA" backend \
    python -m scripts.run_eval answer --user-id <uuid> \
    --corpus ../eval/sample_corpus --environment ec2 --rpm 10
```

- The environment is part of the cache key, so local results are not reused. Compare the printed
  maximum with the Gemini quota left for the day before answering `y`.
- If a rate limit stops the run, nothing is saved. Run it again later: finished calls come from
  `eval/.cache`.
- If verdicts are missing because of provider errors, run it again from the cache, then mark the
  incomplete run `failed` in the SQL editor. Never delete a run.
- To check the cache, run the answer command once more. It must plan 0 calls; answer `N`, which
  saves nothing.

Start the backend again, and copy the cache to your machine:

```
docker compose start backend

# local
scp -i <key.pem> -r ubuntu@<ip>:docintel/eval/.cache eval/
```

Check that both runs appear on the Evaluation page, labeled EC2.

## 9. Before the demo

- The Supabase project is not paused.
- `docker compose logs backend` shows `models warmed up` after the last start.
- You have logged in once and asked one question.

## 10. Teardown

First check that `eval/.cache` and the demo recording are on your machine. Then:

- [ ] Terminate the instance.
- [ ] Release the Elastic IP right after terminating: it keeps costing money until you release it.
- [ ] Delete any EBS volumes and snapshots that are left.
- [ ] Delete the security group and the key pair.
- [ ] Delete the DNS A record.
- [ ] In Supabase Auth, remove the production URL and restore the old Site URL.
- [ ] Optional: rotate the Gemini key and the Supabase secret key, which were stored on the server.
      Create new ones, put them in your local `.env`, then delete the old ones.
- [ ] Check every region in the EC2 console, and the billing dashboard, for anything still running.
- [ ] Check the billing dashboard again the next day: charges appear late.
