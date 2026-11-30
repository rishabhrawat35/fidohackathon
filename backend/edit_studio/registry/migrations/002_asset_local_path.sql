-- The locally-rendered MP4 path, kept beside the durable Drive ref so /api/edit/asset/{id}
-- can STREAM the file (range requests) instead of redirecting the <video> at a Drive /d/ link
-- (which browsers can't play inline). Drive stays the durable copy; local_path is the player source.
ALTER TABLE edit_assets ADD COLUMN local_path TEXT;
