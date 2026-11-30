-- node: edit_studio.registry
-- Style gallery grouping: the parent repo a style was vendored from becomes a
-- collapsible UI section (one section per parent repo), account-agnostic — the
-- grouping lives on the shared catalog style, never on an influencer/account.
--
-- parent_repo = manifest source.repo (the grouping KEY). parent_label = the
-- owner-facing section name. Both are POPULATED AUTHORITATIVELY by
-- registry.sync.sync_styles (runs on every /api/edit/* request); this backfill
-- just gives existing rows sane values before the first re-sync. The CASE below
-- mirrors registry.sync.PARENT_LABELS — keep them in step.

ALTER TABLE styles ADD COLUMN parent_repo  TEXT;   -- grouping key: vendored source.repo (NULL = unparented)
ALTER TABLE styles ADD COLUMN parent_label TEXT;   -- friendly section name ("General" when unparented)

-- Backfill from source_ref ("repo@commit:path"): parent_repo = the repo part.
UPDATE styles
SET parent_repo = substr(source_ref, 1, instr(source_ref, '@') - 1)
WHERE source_ref IS NOT NULL AND instr(source_ref, '@') > 1
  AND substr(source_ref, 1, instr(source_ref, '@') - 1) <> 'owner/repo';

-- Backfill the label: known repos get their name, others a readable fallback,
-- unparented rows "General".
UPDATE styles
SET parent_label = CASE parent_repo
    WHEN 'lemomo-ai/lemo-opuscar'          THEN 'Lemo'
    WHEN 'Vincentwei1021/mg-styles-15'     THEN 'mg-styles-15'
    WHEN 'alchaincyf/huashu-art-motion'    THEN 'Huashu'
    WHEN 'bangtutorial/bang-motion'        THEN 'Bang Motion'
    WHEN 'cloveric/claude-drawing-skill'   THEN 'Claude Drawing'
    ELSE COALESCE(
        -- last path segment, else the repo string, else General
        CASE WHEN instr(parent_repo, '/') > 0
             THEN substr(parent_repo, instr(parent_repo, '/') + 1)
             ELSE parent_repo END,
        'General')
END;

-- Rows with no parent repo at all land in "General".
UPDATE styles SET parent_label = 'General' WHERE parent_repo IS NULL;
