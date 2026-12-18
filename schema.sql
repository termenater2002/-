create table if not exists users(
 id uuid primary key default gen_random_uuid(),email text unique not null,password_hash text not null,
 created_at timestamptz default now(),updated_at timestamptz default now());
create table if not exists user_sessions(
 id uuid primary key default gen_random_uuid(),user_id uuid references users on delete cascade,
 token_hash text unique not null,expires_at timestamptz not null,revoked boolean default false);
create table if not exists species(id uuid primary key default gen_random_uuid(),name text unique,created_at timestamptz default now());
create table if not exists cacti(
 id uuid primary key default gen_random_uuid(),user_id uuid references users,name text not null,
 species_id uuid references species,cover_photo_id uuid,version int default 1,created_at timestamptz default now());
create table if not exists photos(
 id uuid primary key,user_id uuid references users,cactus_id uuid references cacti on delete cascade,
 storage_key text unique,preview_key text,file_size_bytes int,content_type text,purpose text,
 upload_status text default 'waiting_for_upload',created_at timestamptz default now(),uploaded_at timestamptz);
create table if not exists tasks(
 id uuid primary key,user_id uuid references users,cactus_id uuid references cacti on delete cascade,
 photo_id uuid references photos on delete cascade,task_type text,request_id uuid,status text default 'pending_publish',
 attempts int default 0,error jsonb,result jsonb,created_at timestamptz default now(),started_at timestamptz,completed_at timestamptz);
create unique index if not exists one_active on tasks(photo_id,task_type) where status not in ('completed','failed');
create table if not exists task_outbox(
 task_id uuid primary key references tasks on delete cascade,payload jsonb,published_at timestamptz);
create table if not exists analyses(
 task_id uuid primary key references tasks on delete cascade,photo_id uuid references photos on delete cascade,
 result jsonb,created_at timestamptz default now());
create table if not exists timelapses(
 id uuid primary key,cactus_id uuid references cacti on delete cascade,user_id uuid references users,
 task_id uuid unique references tasks on delete cascade,storage_key text unique,photo_count int,created_at timestamptz default now());
create table if not exists timelapse_photos(
 timelapse_id uuid references timelapses on delete cascade,photo_id uuid references photos on delete cascade,
 position int,primary key(timelapse_id,photo_id));
create table if not exists recommendation_templates(
 id uuid primary key default gen_random_uuid(),species_id uuid references species,season text,category text,title text,body text,
 unique(species_id,season,category));
create table if not exists notifications(
 id uuid primary key default gen_random_uuid(),user_id uuid references users,cactus_id uuid references cacti on delete cascade,
 template_id uuid references recommendation_templates,season text,is_read boolean default false,created_at timestamptz default now(),
 unique(user_id,cactus_id,template_id,season));
create table if not exists idempotency_records(
 user_id uuid references users,key text,hash text,response jsonb,created_at timestamptz default now(),primary key(user_id,key));
create table if not exists cleanup(key text primary key,due timestamptz default now());
create index if not exists collection on cacti(user_id,created_at);
create index if not exists history on photos(cactus_id,uploaded_at);
create index if not exists jobs on tasks(status,created_at);
create index if not exists inbox on notifications(user_id,is_read,created_at);
create index if not exists reports on analyses(photo_id,created_at);
create or replace function trash() returns trigger language plpgsql as $$
begin
 insert into cleanup(key) values(old.storage_key) on conflict do nothing;
 if tg_table_name='photos' then
 insert into cleanup(key) values(replace(old.storage_key,'/original','/preview.webp')) on conflict do nothing;
 insert into cleanup(key,due) values(old.storage_key||'.incoming',greatest(now(),old.created_at+interval '16 minutes')) on conflict do nothing;
 update cacti set cover_photo_id=null,version=version+1 where cover_photo_id=old.id;
 end if;
 return old;
end $$;
create or replace trigger remove_picture after delete on photos for each row execute function trash();
create or replace trigger remove_movie after delete on timelapses for each row execute function trash();
