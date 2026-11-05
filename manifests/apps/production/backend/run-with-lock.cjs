const { createRequire } = require('node:module');
const { resolve } = require('node:path');

const appRequire = createRequire(resolve('package.json'));
const { CommandUtils } = appRequire('typeorm/commands/CommandUtils');
const { MigrationExecutor } = appRequire('typeorm/migration/MigrationExecutor');

const lockName = 'reab:production:typeorm-migrations';

async function runMigrations() {
  const dataSource = await CommandUtils.loadDataSource(resolve('dist/config/db.data-source.js'));
  dataSource.setOptions({
    subscribers: [],
    synchronize: false,
    migrationsRun: false,
    dropSchema: false,
    // TypeORM only rebuilds an existing logger for a truthy logging option.
    logging: [],
  });
  await dataSource.initialize();
  const runner = dataSource.createQueryRunner();
  let acquired = false;
  try {
    const [result] = await runner.query('SELECT GET_LOCK(?, 30) AS acquired', [lockName]);
    acquired = Number(result.acquired) === 1;
    if (!acquired) {
      const error = new Error('Timed out waiting for the production migration lock');
      error.code = 'MIGRATION_LOCK_TIMEOUT';
      throw error;
    }

    const executor = new MigrationExecutor(dataSource, runner);
    executor.transaction = dataSource.options.migrationsTransactionMode ?? 'all';
    const applied = await executor.executePendingMigrations();
    console.log(JSON.stringify({ event: 'backend_migrations_complete', applied: applied.map(({ name }) => name) }));
  } finally {
    try {
      if (acquired) await runner.query('SELECT RELEASE_LOCK(?)', [lockName]);
    } finally {
      try {
        await runner.release();
      } finally {
        await dataSource.destroy();
      }
    }
  }
}

runMigrations().catch(error => {
  // Emit a stable failure event without dumping the error object.
  console.error(JSON.stringify({ event: 'backend_migrations_failed', code: error.code ?? error.name }));
  process.exitCode = 1;
});
