import argparse
import json
import sqlite3
from pathlib import Path

import uvicorn

from cvauto.db.store import DomainError, Store
from cvauto.importer.irq_import import import_irq, read_export
from cvauto.seed_demo import seed_demo


def main():
    parser = argparse.ArgumentParser(prog='cvauto')
    commands = parser.add_subparsers(dest='command', required=True)
    for name in ('serve', 'init-db', 'seed-demo', 'import-irq'):
        cmd = commands.add_parser(name)
        cmd.add_argument('--db', type=Path, default=Path('data/cvauto.db'))
        if name == 'import-irq':
            cmd.add_argument('export', type=Path)
        elif name == 'serve':
            cmd.add_argument('--port', type=int, default=8800)
    args = parser.parse_args()
    try:
        if args.command == 'serve':
            from cvauto.api.app import create_app

            uvicorn.run(create_app(args.db, port=args.port), host='127.0.0.1', port=args.port,
                        proxy_headers=False, access_log=False)
            return
        store = Store(args.db)
        store.initialize()
        if args.command == 'init-db':
            print(f'Initialized SQLite database: {store.path}')
        elif args.command == 'seed-demo':
            print(json.dumps(seed_demo(store), indent=2))
        else:
            with store.transaction(write=True) as repo:
                result = import_irq(repo, read_export(args.export))
            print(json.dumps(result, indent=2))
    except (DomainError, OSError, ValueError, sqlite3.IntegrityError) as error:
        parser.exit(1, f'cvauto: {error}\n')


if __name__ == '__main__':
    main()
