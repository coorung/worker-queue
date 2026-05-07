-- PostgreSQL schema for the Naver news example.
-- The worker UPSERTs into `news_articles` once per successful collection.
--
-- Run on first boot:
--   psql $PG_DSN -f schema.sql

CREATE TABLE IF NOT EXISTS news_articles (
    id              BIGSERIAL PRIMARY KEY,
    url             TEXT        NOT NULL UNIQUE,
    source          TEXT        NOT NULL,           -- e.g. "naver_news"
    section         TEXT,                           -- 정치/경제/사회 ...
    title           TEXT        NOT NULL,
    publisher       TEXT,                           -- 언론사명
    author          TEXT,
    published_at    TIMESTAMPTZ,
    content         TEXT,
    raw_html_size   INTEGER,
    collected_at    TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at      TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE INDEX IF NOT EXISTS idx_news_articles_published_at
    ON news_articles (published_at DESC);

CREATE INDEX IF NOT EXISTS idx_news_articles_collected_at
    ON news_articles (collected_at DESC);

CREATE INDEX IF NOT EXISTS idx_news_articles_section
    ON news_articles (section);
