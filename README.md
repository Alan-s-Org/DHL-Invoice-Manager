# DHL Invoice Matcher

Application web pour la gestion des factures DHL (Saint-Barthélemy).

## Fonctionnalites

- **Synchronisation automatique** des factures depuis le portail Odoo DHL
- **Parsing PDF** pour extraire les numeros AWB des documents OB_/IB_
- **Matching automatique** des factures FDDQ aux factures FRET via AWB
- **Interface web** intuitive pour visualiser et rechercher les factures

## Types de factures

### Factures FRET (format `DHL25-xx-xxx`)
Factures de transport avec documents OB_/IB_ attaches contenant les AWB.

### Factures FDDQ (format `FDDQ26-xxxxx`)
Factures de droit de quai, contiennent directement le numero AWB.

## Installation

### Prerequisites

- Python 3.11+
- Node.js 18+

### Backend

```bash
pip install -r backend/requirements.txt

# Démarrer le serveur (depuis la racine du dépôt : le backend est un package)
uvicorn backend.main:app --reload --port 8000
```

### Frontend

```bash
cd frontend
npm install
npm run dev
```

L'application sera disponible sur http://localhost:5173

### Tests

```bash
pip install pytest httpx
python -m pytest backend/tests -q
cd frontend && npm run build
```

## Configuration

Créer un fichier `.env` à la racine :

```env
# Serveur Odoo utilisé pour la connexion et la synchronisation (jamais fourni par le navigateur)
ODOO_URL=https://dhl.antelopesbh.fr
ODOO_DB=irokoo-antelope-main-8818808

# Facultatif : identifiants Odoo autorisés à se connecter, séparés par des virgules.
# Le portail Antelope a des comptes pour tous les clients du transitaire : sans
# cette liste, n'importe lequel d'entre eux peut ouvrir l'application.
ALLOWED_LOGINS=moi@exemple.com

# Facultatif : à qui rattacher les données créées avant l'isolation par utilisateur
LEGACY_DATA_OWNER_EMAIL=moi@exemple.com

# Facultatif : autres origines autorisées à appeler l'API (CORS)
CORS_ORIGINS=

DATABASE_URL=sqlite:///./data/invoices.db
PDF_STORAGE_PATH=./data/pdfs
```

Chaque utilisateur ne voit que ses propres factures et colis : le filtre est appliqué
automatiquement à toutes les requêtes (`backend/tenancy.py`).

## API

Les routes sont regroupées par domaine dans `backend/routers/`. La liste complète est
sur `/docs` (Swagger) une fois le serveur lancé. Les principales :

| Endpoint | Description |
|----------|-------------|
| `POST /api/sync` | Lance la synchronisation Odoo |
| `GET /api/home` | Écran Accueil : totaux et liste « À faire » |
| `GET /api/search?q=` | Recherche globale (Ctrl+K) : factures, AWB, colis |
| `GET /api/v2/invoices/all` | Factures FRET + DDQ, onglets par statut, totaux |
| `POST /api/invoices/{type}/{id}/payment-url` | Lien de paiement PayZen via Odoo |
| `GET /api/tracking` | Colis suivis (Ship24 / DHL) |
| `GET /api/accounting/summary` | Comptes : résumé par période |

## Structure du projet

```
DHL-Invoice-Manager/
├── backend/
│   ├── main.py              # App FastAPI : démarrage, middlewares, inclusion des routers
│   ├── common.py            # Helpers partagés (logs, réglages, chemins des PDF)
│   ├── routers/             # Routes par domaine
│   │   ├── sync.py          #   synchronisation Odoo et réglages auto
│   │   ├── home.py          #   Accueil, recherche globale, stats
│   │   ├── invoices.py      #   factures FRET / DDQ
│   │   ├── payments.py      #   paiement PayZen, retour de paiement, preuves
│   │   ├── pdfs.py          #   téléchargement des PDF
│   │   ├── shipments.py     #   expéditions, envois, AWB
│   │   ├── tracking.py      #   suivi des colis, webhooks Ship24
│   │   ├── accounting.py    #   Comptes
│   │   ├── notes.py         #   notes sur les factures
│   │   ├── push.py          #   notifications push
│   │   ├── auth.py          #   connexion / déconnexion
│   │   └── admin.py         #   maintenance : debug, re-parsing, corrections
│   ├── tenancy.py           # Isolation des données par utilisateur
│   ├── api_sync.py          # Synchronisation Odoo (XML-RPC)
│   ├── odoo_api_client.py   # Client API Odoo
│   ├── pdf_parser.py        # Extraction AWB des PDFs
│   ├── matcher.py           # Matching FRET / DDQ par AWB
│   ├── models.py            # Modèles SQLAlchemy
│   ├── database.py          # Config DB
│   ├── scripts/             # Migrations ponctuelles (python -m backend.scripts.<nom>)
│   └── tests/
├── frontend/
│   ├── src/
│   │   ├── App.jsx          # Navigation : Accueil, Factures, Colis, Comptes
│   │   ├── api.js
│   │   ├── lib/             # utils, paiement, toasts
│   │   └── components/
│   └── package.json
└── data/                    # Base SQLite et cache des PDF (hors git)
```

## Logique de matching

```
FACTURE FRET (DHL25-xx-xxx)
│
├── Document OB_xxxx.pdf
│   ├── AWB 2566927860 ──┐
│   └── AWB 7367301734 ──┤
│                        │
└── Document IB_xxxx.pdf │
    └── AWB yyyyyyyyyy ──┤
                         │
                         ▼
                  MATCHING PAR AWB
                         │
FACTURES FDDQ            │
├── FDDQ26-00753 (AWB 2566927860) ◄──┘
└── FDDQ26-00754 (AWB 7367301734) ◄──┘
```

## Licence

Projet privé - © Alan Strok
