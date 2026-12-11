"""Table t_roles : les auteurs des modifications deviennent une clé étrangère

`user_update`, dans `t_infos_base_site` comme dans `suivi_infos_base_site`,
était une chaîne recopiée par le frontend, de la forme « NOM Prénom (672) ».
Le nombre entre parenthèses est l'id_role UsersHub : c'est lui seul qu'on
garde, en référence vers une table locale `t_roles`.

`t_roles` est peuplée ici de tous les rôles déjà cités, avec le nom tel qu'il
apparaît dans leur modification la plus récente — on ne sait pas y séparer
le nom du prénom (« IBOUROI Mohamed Thani »), il va donc entier dans
`nom_role`. `uuid_role`, le `sub` Keycloak, reste vide : il est posé à la
première connexion, quand le compte est reconnu par son attribut
`legacy_id_role` (voir `auth.py`), et le nom est alors remplacé par celui du
compte.

Le nom de colonne `user_update` est conservé : le trigger
`log_t_infos_base_site_update` le recopie d'une table à l'autre et l'exclut du
diff, et il continue de fonctionner une fois les deux colonnes en entier.

Les comptes créés directement dans Keycloak, sans id_role UsersHub, en
reçoivent un de `t_roles_id_role_seq`, qui part de 1 000 000 pour ne jamais
rencontrer un identifiant UsersHub.

Revision ID: e2a9c5d71b48
Revises: b7e4d1f93c02
Create Date: 2026-12-11

"""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision = 'e2a9c5d71b48'
down_revision = 'b7e4d1f93c02'
branch_labels = None
depends_on = None

#: « NOM Prénom (672) » → 672 ; une valeur qui ne suit pas ce motif ferait
#: échouer la conversion, ce qui est voulu : mieux vaut s'arrêter que perdre
#: un auteur.
ID_ROLE = r"(regexp_match(user_update, '\((\d+)\)\s*$'))[1]::integer"
NOM = r"nullif(trim(regexp_replace(user_update, '\(\d+\)\s*$', '')), '')"


def upgrade():
    op.execute("CREATE SEQUENCE t_roles_id_role_seq START WITH 1000000")
    op.create_table(
        't_roles',
        sa.Column('id_role', sa.Integer(),
                  server_default=sa.text("nextval('t_roles_id_role_seq')"), nullable=False),
        sa.Column('uuid_role', postgresql.UUID(as_uuid=False), nullable=True),
        sa.Column('identifiant', sa.String(), nullable=True),
        sa.Column('prenom_role', sa.String(), nullable=True),
        sa.Column('nom_role', sa.String(), nullable=True),
        sa.Column('email', sa.String(), nullable=True),
        sa.Column('date_insert', sa.DateTime(), nullable=True),
        sa.Column('date_update', sa.DateTime(), nullable=True),
        sa.PrimaryKeyConstraint('id_role'),
        sa.UniqueConstraint('uuid_role'),
    )
    op.execute("ALTER SEQUENCE t_roles_id_role_seq OWNED BY t_roles.id_role")

    # Le nom de la citation la plus récente : un utilisateur a pu changer de
    # nom d'une modification à l'autre.
    op.execute(f"""
        INSERT INTO t_roles (id_role, nom_role, date_insert)
        SELECT DISTINCT ON (id_role) id_role, nom, now()
          FROM (
                SELECT {ID_ROLE} AS id_role, {NOM} AS nom, date_update
                  FROM t_infos_base_site WHERE user_update IS NOT NULL
                UNION ALL
                SELECT {ID_ROLE}, {NOM}, date_update
                  FROM suivi_infos_base_site WHERE user_update IS NOT NULL
               ) cites
         ORDER BY id_role, date_update DESC NULLS LAST
    """)

    for table in ('t_infos_base_site', 'suivi_infos_base_site'):
        op.execute(f"ALTER TABLE {table} ALTER COLUMN user_update TYPE integer USING {ID_ROLE}")
        op.create_foreign_key(f'fk_{table}_user_update', table, 't_roles', ['user_update'], ['id_role'])


def downgrade():
    for table in ('t_infos_base_site', 'suivi_infos_base_site'):
        op.drop_constraint(f'fk_{table}_user_update', table, type_='foreignkey')
        # Un USING d'ALTER TYPE n'accepte pas de sous-requête : on passe par
        # une colonne texte, remplie par jointure.
        op.add_column(table, sa.Column('user_update_texte', sa.String()))
        op.execute(f"""
            UPDATE {table} t
               SET user_update_texte = concat_ws(' ', r.nom_role, r.prenom_role) || ' (' || r.id_role || ')'
              FROM t_roles r
             WHERE r.id_role = t.user_update
        """)
        op.drop_column(table, 'user_update')
        op.alter_column(table, 'user_update_texte', new_column_name='user_update')
    op.drop_table('t_roles')
