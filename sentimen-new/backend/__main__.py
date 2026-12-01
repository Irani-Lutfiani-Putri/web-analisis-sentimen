import argparse
import logging
import os

from .db import Store, load_settings


def main():
    load_settings()
    parser = argparse.ArgumentParser(description='Backend analisis sentimen')
    modes = parser.add_subparsers(dest='mode', required=True)
    modes.add_parser('init-db')
    worker = modes.add_parser('worker')
    worker.add_argument('--once', action='store_true')
    server = modes.add_parser('serve')
    server.add_argument('--host', default='127.0.0.1')
    server.add_argument('--port', type=int, default=int(os.getenv('BACKEND_PORT', '5056')))
    args = parser.parse_args()
    if args.mode == 'init-db':
        Store().migrate()
    elif args.mode == 'worker':
        from .worker import run_worker
        logging.basicConfig(level=logging.INFO)
        try:
            run_worker(Store(), args.once)
        except KeyboardInterrupt:
            pass
    else:
        from .app import create_app
        if not os.getenv('INTERNAL_TOKEN'):
            parser.error('Atur INTERNAL_TOKEN sebelum menjalankan backend.')
        create_app().run(host=args.host, port=args.port)


if __name__ == '__main__':
    main()
