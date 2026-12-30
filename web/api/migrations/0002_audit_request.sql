-- What was asked for, while the outcome is 'unknown'. Without it nobody could tell what to look
-- for in the book. Emptied once the write is known to be saved, because `after` then says more.
ALTER TABLE audit ADD COLUMN request TEXT;
