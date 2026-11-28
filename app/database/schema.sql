-- Schema completo para Supabase (PostgreSQL) - Agente Dólar POC

CREATE TABLE IF NOT EXISTS public.leads (
    id SERIAL PRIMARY KEY,
    company_name TEXT NOT NULL,
    clean_name TEXT,
    phone TEXT UNIQUE,
    raw_phone TEXT,
    website TEXT,
    has_site BOOLEAN DEFAULT FALSE,
    site_diagnosis TEXT DEFAULT 'no_site',
    category TEXT,
    city TEXT,
    address TEXT,
    rating REAL,
    maps_url TEXT,
    instagram TEXT,
    facebook TEXT,
    emails TEXT,
    score INTEGER DEFAULT 0,
    is_relevant BOOLEAN DEFAULT FALSE,
    analysis_summary TEXT,
    trigger_message TEXT,
    message_status TEXT DEFAULT 'pending', -- queued | pending | sent | replied | opt_out | failed | skipped
    sent_at TIMESTAMPTZ,
    replied_at TIMESTAMPTZ,
    last_reply_text TEXT,
    whatsapp_jid TEXT,
    error_reason TEXT,
    source TEXT DEFAULT 'maps_scraper',
    created_at TIMESTAMPTZ DEFAULT NOW(),
    updated_at TIMESTAMPTZ DEFAULT NOW()
);

-- Garantir compatibilidade caso a tabela leads já exista da versão inicial do POC
ALTER TABLE public.leads ADD COLUMN IF NOT EXISTS clean_name TEXT;
ALTER TABLE public.leads ADD COLUMN IF NOT EXISTS raw_phone TEXT;
ALTER TABLE public.leads ADD COLUMN IF NOT EXISTS site_diagnosis TEXT DEFAULT 'no_site';
ALTER TABLE public.leads ADD COLUMN IF NOT EXISTS address TEXT;
ALTER TABLE public.leads ADD COLUMN IF NOT EXISTS rating REAL;
ALTER TABLE public.leads ADD COLUMN IF NOT EXISTS maps_url TEXT;
ALTER TABLE public.leads ADD COLUMN IF NOT EXISTS is_relevant BOOLEAN DEFAULT FALSE;
ALTER TABLE public.leads ADD COLUMN IF NOT EXISTS analysis_summary TEXT;
ALTER TABLE public.leads ADD COLUMN IF NOT EXISTS trigger_message TEXT;
ALTER TABLE public.leads ADD COLUMN IF NOT EXISTS message_status TEXT DEFAULT 'pending';
ALTER TABLE public.leads ADD COLUMN IF NOT EXISTS sent_at TIMESTAMPTZ;
ALTER TABLE public.leads ADD COLUMN IF NOT EXISTS replied_at TIMESTAMPTZ;
ALTER TABLE public.leads ADD COLUMN IF NOT EXISTS last_reply_text TEXT;
ALTER TABLE public.leads ADD COLUMN IF NOT EXISTS whatsapp_jid TEXT;
ALTER TABLE public.leads ADD COLUMN IF NOT EXISTS error_reason TEXT;
ALTER TABLE public.leads ADD COLUMN IF NOT EXISTS source TEXT DEFAULT 'maps_scraper';
ALTER TABLE public.leads ADD COLUMN IF NOT EXISTS created_at TIMESTAMPTZ DEFAULT NOW();
ALTER TABLE public.leads ADD COLUMN IF NOT EXISTS updated_at TIMESTAMPTZ DEFAULT NOW();

CREATE INDEX IF NOT EXISTS idx_leads_relevant_status ON public.leads (is_relevant, message_status, score DESC);

CREATE TABLE IF NOT EXISTS public.scraper_jobs (
    id SERIAL PRIMARY KEY,
    query TEXT NOT NULL,
    location TEXT,
    status TEXT DEFAULT 'running',
    found_count INTEGER DEFAULT 0,
    inserted_count INTEGER DEFAULT 0,
    relevant_count INTEGER DEFAULT 0,
    error_message TEXT,
    created_at TIMESTAMPTZ DEFAULT NOW(),
    finished_at TIMESTAMPTZ
);

CREATE TABLE IF NOT EXISTS public.processed_files (
    filename TEXT PRIMARY KEY,
    total_rows INTEGER DEFAULT 0,
    inserted_rows INTEGER DEFAULT 0,
    processed_at TIMESTAMPTZ DEFAULT NOW()
);
