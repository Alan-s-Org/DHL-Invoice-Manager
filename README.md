# DHL Invoice Matcher

Application web pour rapprocher les factures DHL d'Antelope (Saint-Barthelemy).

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
- Playwright browsers

### Backend

```bash
cd backend
pip install -r requirements.txt
playwright install chromium

# Demarrer le serveur
uvicorn main:app --reload --port 8000
```

### Frontend

```bash
cd frontend
npm install
npm run dev
```

L'application sera disponible sur http://localhost:5173

## Configuration

Creer un fichier `.env` a la racine:

```env
ODOO_URL=https://dhl.antelopesbh.fr
ODOO_DB=irokoo-antelope-main-8818808
ODOO_USER=votre_email
ODOO_PASSWORD=votre_mot_de_passe

DATABASE_URL=sqlite:///./data/invoices.db
PDF_STORAGE_PATH=./data/pdfs
```

## API Endpoints

| Endpoint | Description |
|----------|-------------|
| `POST /api/sync` | Lance la synchronisation |
| `GET /api/stats` | Statistiques dashboard |
| `GET /api/invoices/fret` | Liste factures FRET |
| `GET /api/invoices/fret/{id}` | Detail facture FRET |
| `GET /api/invoices/fddq` | Liste factures FDDQ |
| `GET /api/awb/{number}` | Recherche AWB |
| `GET /api/pdf/fret/{id}` | Telecharger PDF FRET |
| `GET /api/pdf/fddq/{id}` | Telecharger PDF FDDQ |

## Structure du projet

```
dhl-invoice-matcher/
├── backend/
│   ├── main.py              # FastAPI app
│   ├── odoo_client.py       # Client scraping Odoo
│   ├── pdf_parser.py        # Extraction AWB des PDFs
│   ├── matcher.py           # Logique de matching
│   ├── models.py            # Modeles SQLAlchemy
│   └── database.py          # Config DB
├── frontend/
│   ├── src/
│   │   ├── App.jsx
│   │   ├── api.js
│   │   └── components/
│   └── package.json
├── data/
│   ├── invoices.db          # Base SQLite
│   └── pdfs/                # Cache des PDFs
└── README.md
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

Projet prive - Antelope SBH
