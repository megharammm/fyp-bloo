-- WP-06: crawl identity is (source_id, canonical_url), not the file hash.
--
-- Two different URLs may legitimately serve identical text, so the live
-- content-hash guard only applies to uploads and content/ files (source_id is
-- null). Crawl rows are protected by their URL instead. Archived rows stay
-- exempt so a changed page can keep its history.

drop index if exists documents_file_hash_live_uidx;

create unique index if not exists documents_file_hash_live_uidx
    on documents (file_hash)
    where status <> 'archived' and source_id is null;

create unique index if not exists documents_crawl_url_live_uidx
    on documents (source_id, canonical_url)
    where source_id is not null
      and canonical_url is not null
      and status <> 'archived';

create index if not exists documents_source_idx
    on documents (source_id, created_at desc);

create unique index if not exists sources_name_uidx
    on sources (name);
