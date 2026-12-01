from alembic import op
import sqlalchemy as sa

revision = '0001_initial'
down_revision = None


def upgrade():
    c, integer, text = sa.Column, sa.Integer, sa.String
    def pk():
        return c('id', integer, primary_key=True)
    def fk(name, table, nullable=False):
        return c(name, integer, sa.ForeignKey(f'{table}.id'), nullable=nullable)
    def required(name, typ=text):
        return c(name, typ, nullable=False)

    op.create_table('datasets', pk(), required('owner'), required('name'),
                    required('source'), required('status'), required('rejected', integer),
                    c('video_id', text), c('fetched_at', text), required('created_at'))
    op.create_table('comments', pk(), fk('dataset_id', 'datasets'), required('text'),
                    c('cleaned', text), c('label', text), c('youtube_id', text),
                    required('manual_excluded', sa.Boolean), c('reason', text),
                    required('needs_review', sa.Boolean))
    op.create_table('runs', pk(), required('owner'), fk('dataset_id', 'datasets'),
                    required('kind'), c('artifact', text), required('result', sa.JSON),
                    required('created_at'))
    op.create_table('predictions', pk(), fk('run_id', 'runs'), required('text'),
                    c('actual', text), required('predicted'))
    op.create_table('jobs', pk(), required('owner'), fk('dataset_id', 'datasets'),
                    required('kind'), required('status'), required('params', sa.JSON),
                    c('error', text), fk('run_id', 'runs', nullable=True), required('created_at'))
    for table, fields in {'datasets': ['owner'], 'comments': ['dataset_id'],
                          'runs': ['owner'], 'predictions': ['run_id'],
                          'jobs': ['owner', 'dataset_id', 'status']}.items():
        for field in fields:
            op.create_index(f'ix_{table}_{field}', table, [field])


def downgrade():
    for table in ('jobs', 'predictions', 'runs', 'comments', 'datasets'):
        op.drop_table(table)
