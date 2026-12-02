# 🎶 masterpiece

Pipeline pessoal e multiusuário de telemetria musical: coleta scrobbles/listens do **ListenBrainz** (ou **Last.fm**), enriquece capas e fotos via **Deezer**, armazena em **PostgreSQL**, exibe uma parede de capas no **Django** e painéis analíticos no **Grafana** — tudo atrás de um reverse proxy **Caddy** com SSO, containerizado com Docker Compose.

```
┌─────────────────┐      ┌──────────────────────────┐      ┌──────────────────┐
│  ListenBrainz   │      │    masterpiece (Django)  │      │     Caddy 2      │
│  Last.fm /      │ ───► │  collector + enrich_img  │      │  Reverse Proxy   │
│  Deezer API     │      │  landing + /login/       │ ◄──► │  (:8080 -> :80)  │
└─────────────────┘      │  /auth/grafana-check/    │      └────────┬─────────┘
                         └────────────┬─────────────┘               │
                                      ▼                             ▼
                         ┌──────────────────────────┐      ┌──────────────────┐
                         │  PostgreSQL 16           │ ◄─── │  Grafana OSS     │
                         │  (role grafana_ro)       │      │  (/grafana/ SSO) │
                         └──────────────────────────┘      └──────────────────┘
```

> **Demonstra:** Python · Django · PostgreSQL · Docker Compose · Caddy Forward-Auth · Grafana Auth Proxy · REST APIs · Observabilidade

---

## Funcionalidades

- **Coleta multiusuário** — suporta **ListenBrainz** (padrão, gratuito e sem API key obrigatória) e **Last.fm**, iterando sobre todos os `Profile` cadastrados
- **Idempotência** — constraint única `(source_user, track, played_at)` impede duplicações
- **Enriquecimento de imagens** — comando `enrich_images` busca fotos de artistas (`picture_xl`) e capas de álbuns (`cover_xl`) via **Deezer API** (e `album.getInfo` do Last.fm quando disponível)
- **Landing page com parede de capas** — KPIs, parede de capas dos top álbuns (30d), top artistas com foto e últimos scrobbles com fallback (`cover-fallback.png`)
- **Autenticação própria & SSO** — rotas `/login/` e `/register/` separadas; o **Caddy** valida a sessão via `/auth/grafana-check/` e injeta `X-WEBAUTH-USER` no Grafana (`Viewer`, sem Explore e sem porta 3000 exposta no host)
- **Isolamento por usuário** — dados da landing e dos 12 painéis do Grafana filtrados por `source_user` / `${__user.login}`
- **12 painéis no Grafana** — incluindo *Top 10 Faixas* com capa, *Top Álbuns com Capa*, *Top Artistas com Foto* (Business Text) e *Descoberta: Artistas Novos por Mês*

---

## Pré-requisitos

- [Docker](https://docs.docker.com/get-docker/) e [Docker Compose](https://docs.docker.com/compose/install/) (v2+)
- Uma conta no [ListenBrainz](https://listenbrainz.org/) (ou [Last.fm](https://www.last.fm/) com API key)

## Quick Start

```bash
# 1. Clone o repositório
git clone https://github.com/Nyemoon/music.git
cd music

# 2. Configure as variáveis de ambiente
cp .env.example .env
# Edite o .env (ex.: LISTENBRAINZ_USER, POSTGRES_PASSWORD, DJANGO_SECRET_KEY)

# 3. Suba todos os serviços (db, web, collector, grafana, caddy)
docker compose up -d

# 4. Aplique as migrations e crie o superusuário do admin
docker compose exec web python manage.py migrate
docker compose exec web python manage.py createsuperuser

# 5. (Opcional) Enriquecer capas de álbuns e fotos de artistas
docker compose exec web python manage.py enrich_images
```

Acesse tudo pelo ponto de entrada único do **Caddy**:

| Rota | Descrição |
|------|-----------|
| [localhost:8080/login/](http://localhost:8080/login/) | Login (ou crie conta em `/register/`) |
| [localhost:8080/](http://localhost:8080/) | Landing page (KPIs, parede de capas, top artistas, últimos scrobbles) |
| [localhost:8080/grafana/](http://localhost:8080/grafana/) | Dashboard Grafana com SSO automático |
| [localhost:8080/admin/](http://localhost:8080/admin/) | Django Admin (com miniaturas de capas e fotos) |
| [localhost:8080/health](http://localhost:8080/health) | Health check (`{"status": "ok", "db": "ok"}`) |

> **Segurança:** a porta `3000` do Grafana **não** é exposta no host. Todo acesso ao Grafana passa pelo Caddy (`forward_auth` em `/auth/grafana-check/`).

---

## Arquitetura

| Container | Imagem | Descrição |
|-----------|--------|-----------|
| `caddy` | `caddy:2-alpine` | Reverse proxy (`:8080 -> :80`), protege `/grafana/*` via `forward_auth` |
| `web` | `python:3.12-slim` | Django: `/login/`, `/register/`, landing `/`, `/auth/grafana-check/`, admin, `/health` |
| `collector` | `python:3.12-slim` | Mesmo código Django rodando `sync_listenbrainz --loop` |
| `db` | `postgres:16-alpine` | Armazenamento com volume persistente + role `grafana_ro` |
| `grafana` | `grafana-oss:11.4.0` | Dashboards provisionados + auth proxy (`X-WEBAUTH-USER`) + plugin Business Text |

---

## Modelo de Dados

```
Profile (user → User, lastfm_username)
Artist  (name, mbid, tags[], tags_updated_at, image_url, image_checked_at)
Album   (title, artist → Artist, mbid, image_url, image_checked_at)
Track   (title, artist → Artist, album → Album?, mbid)
Scrobble(track → Track, played_at, source_user)
```

- **Idempotência:** constraint `UNIQUE(source_user, track, played_at)`
- **Multiusuário:** `Scrobble.source_user` armazena o `username` do usuário Django; os dados da landing e do Grafana filtram por esse campo
- **Timestamps em UTC:** fuso `America/Fortaleza` aplicado apenas na visualização
- **Cache de imagens:** `image_checked_at` evita reconsultas desnecessárias (TTL de 30 dias)

---

## Comandos do Pipeline

```bash
# Sync incremental do ListenBrainz (todos os Profiles ou LISTENBRAINZ_USER)
docker compose exec web python manage.py sync_listenbrainz

# Carga completa do histórico no ListenBrainz
docker compose exec web python manage.py sync_listenbrainz --full

# Sync via Last.fm (caso use Last.fm)
docker compose exec web python manage.py sync_lastfm

# Preencher capas de álbuns e fotos de artistas faltantes
docker compose exec web python manage.py enrich_images --limit 50
docker compose exec web python manage.py enrich_images --force
```

---

## Dashboards Grafana

Provisionado por código em [music-overview.json](grafana/dashboards/music-overview.json) com 12 painéis (todos filtrados por `s.source_user = '${__user.login}'`):

| Painel | Tipo | Descrição |
|--------|------|-----------|
| Total de Scrobbles | Stat | Contagem total no período |
| Artistas Únicos | Stat | Artistas distintos |
| Faixas Únicas | Stat | Faixas distintas |
| Músicas por Dia | Série temporal | Barras de scrobbles diários |
| Top 10 Artistas | Bar gauge | Artistas mais ouvidos |
| Top 10 Faixas | Tabela | Faixas mais tocadas com **Capa** (`image`) |
| Hora × Dia da Semana | Bar chart | Distribuição por hora e dia |
| Top Tags (Gêneros) | Bar gauge | Gêneros mais frequentes |
| Evolução do Gosto | Série temporal | Top tags empilhadas por mês |
| Top Álbuns com Capa | Business Text | Grade visual com capas e plays |
| Top Artistas com Foto | Business Text | Grade visual com fotos circulares |
| Descoberta: Artistas Novos por Mês | Série temporal | Novos artistas ouvidos por mês |

---

## Estrutura do Repositório

```
masterpiece/
├── .env.example
├── .gitignore
├── Caddyfile                     # Reverse proxy + forward_auth para /grafana/*
├── docker-compose.yml            # 5 serviços: db, web, collector, grafana, caddy
├── Dockerfile                    # python:3.12-slim-bookworm
├── requirements.txt
├── pyproject.toml                # Config do pytest e ruff
├── manage.py
│
├── config/                       # Projeto Django
│   ├── settings.py
│   ├── urls.py                   # /, /login/, /register/, /logout/, /auth/grafana-check/, /sync/, /admin/, /health
│   ├── wsgi.py
│   └── asgi.py
│
├── music/                        # App Django
│   ├── models.py                 # Profile, Artist, Album, Track, Scrobble
│   ├── admin.py                  # Admin com miniaturas (image_preview) e filtros
│   ├── views.py                  # Auth, landing com parede de capas, grafana_auth_check, sync, health
│   ├── listenbrainz.py           # Cliente da API ListenBrainz v1
│   ├── lastfm.py                 # Cliente da API Last.fm 2.0
│   ├── deezer.py                 # Cliente público da Deezer API (artistas e álbuns)
│   ├── services.py               # Sync incremental + enrich_missing_images
│   ├── management/commands/
│   │   ├── sync_listenbrainz.py
│   │   ├── sync_lastfm.py
│   │   └── enrich_images.py
│   ├── migrations/
│   │   ├── 0001_initial.py
│   │   ├── 0002_images.py
│   │   ├── 0003_profile.py
│   │   └── 0004_migrate_scrobbles_source_user.py
│   ├── static/music/img/
│   │   └── cover-fallback.png    # Fallback para álbuns/artistas sem imagem
│   ├── templates/music/
│   │   ├── dashboard.html        # Landing page + parede de capas
│   │   └── login.html            # Login e registro com abas
│   └── tests/
│       ├── test_collector.py     # Coletor Last.fm e captura de capas
│       ├── test_images.py        # Cliente Deezer e enrich_missing_images
│       ├── test_listenbrainz.py  # Cliente e sync ListenBrainz
│       └── test_views.py         # Health, auth, forward-auth e isolamento multiusuário
│
├── grafana/
│   ├── provisioning/
│   │   ├── datasources/postgres.yml
│   │   └── dashboards/dashboards.yml
│   └── dashboards/
│       └── music-overview.json   # 12 painéis com filtro por usuário
│
└── scripts/
    └── init-grafana-ro.sh        # Cria role grafana_ro no Postgres
```

---

## Testes

```bash
# Lint (ruff)
docker compose exec web python -m ruff check .

# Testes unitários e de integração (16 testes)
docker compose exec web python -m pytest -v
```

---

## Stack

| Tecnologia | Versão |
|------------|--------|
| Python | 3.12 |
| Django | 5.1.4 |
| PostgreSQL | 16 (Alpine) |
| Grafana OSS | 11.4.0 |
| Caddy | 2 (Alpine) |
| psycopg | 3.2.13 |
| pytest | 8.3.4 |
| ruff | 0.8.4 |

---

## Roadmap

- [x] Fase 1 — Imagens no pipeline (Last.fm + Deezer + `enrich_images` + Admin)
- [x] Fase 2 — Parede de capas na landing + painéis com imagem no Grafana
- [x] Fase 3 — Login próprio (`/login/`, `/register/`) + Caddy `forward_auth` + isolamento multiusuário
- [x] Fase 4 (código) — Hardening (`gunicorn` + `whitenoise`), `docker-compose.prod.yml`, `Caddyfile.prod`, CI (`linux/arm64`) e `scripts/backup.sh`
- [ ] Fase 4 (infra) — Provisionar VM ARM na Oracle Cloud e apontar DNS

---

## Produção (Oracle Cloud / HTTPS)

Suba o stack em produção usando o override `docker-compose.prod.yml` (que ativa `gunicorn`, `WhiteNoise`, logs rotacionados e HTTPS automático via `Caddyfile.prod`):

```bash
# No .env de produção:
# DJANGO_DEBUG=0
# DOMAIN=masterpiece.seudominio.com
# DJANGO_ALLOWED_HOSTS=masterpiece.seudominio.com
# CSRF_TRUSTED_ORIGINS=https://masterpiece.seudominio.com

docker compose -f docker-compose.yml -f docker-compose.prod.yml up -d --build
```

Backup diário do PostgreSQL (com retenção padrão de 14 dias):

```bash
./scripts/backup.sh
# Restore:
# gunzip -c backups/music_YYYYMMDD_HHMMSS.sql.gz | docker compose exec -T db psql -U music -d music
```

---

## Licença

MIT
