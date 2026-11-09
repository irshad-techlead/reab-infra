const { test } = require('node:test');
const assert = require('node:assert/strict');
const { expectedSourcePolicy, validateSourcePrivileges } = require('./production-source-policy.cjs');
const empty = () => ({ global: [], schemas: [], tables: [], columns: [], grants: [] });
test('progress cutover can reconcile counters but cannot modify legacy rows or read account fields', () => {
  const policy = expectedSourcePolicy('progress-cutover');
  assert.equal(policy.tables.byte_watched, undefined);
  assert.equal(policy.tables.byte_videos, undefined);
  assert.deepEqual(policy.columns.byte_videos.UPDATE, ['real_views','total_views']);
  assert.equal(policy.columns.byte_watched.UPDATE, undefined);
  assert.equal(policy.tables.users, undefined);
  assert.equal(policy.columns.users, undefined);
  for (const [table, permission] of [['byte_watched','UPDATE'],['byte_watched','SELECT'],['users','SELECT'],['byte_videos','UPDATE']]) {
    const actual = empty();
    actual.tables.push({schema_name:'flightcontrol',table_name:table,permission,grantable:'NO'});
    assert.throws(() => validateSourcePrivileges(policy,actual));
  }
});
test('the relay has only its outbox table, with no application or schema rights', () => {
  assert.deepEqual(expectedSourcePolicy('relay'), { tables: { analytics_domain_outbox: ['SELECT', 'UPDATE', 'DELETE'] }, columns: {} });
  assert.throws(() => expectedSourcePolicy('admin'));
});
test('history excludes auth/bank fields and writes only tracking registries and correction acknowledgements', () => {
  const policy = expectedSourcePolicy('history');
  assert.equal(policy.tables.users, undefined);
  for (const key of ['password', 'email', 'new_email', 'fullname', 'session_invalidated_at']) assert.ok(!policy.columns.users.SELECT.includes(key));
  assert.deepEqual(Object.keys(policy.columns).filter(table => Object.keys(policy.columns[table]).some(action => action !== 'SELECT')).sort(), ['analytics_collection_scope', 'analytics_retained_changes', 'analytics_retained_scope']);
  assert.deepEqual(policy.columns.analytics_retained_changes, { UPDATE: ['applied'] });
  assert.ok(Object.values(policy.tables).every(actions => actions.join(',') === 'SELECT'));
});
test('existing global, schema, foreign-table, inherited-role and grant-option access stops provisioning', () => {
  const policy = expectedSourcePolicy('history');
  const faults = [
    a => a.global.push({ permission: 'SUPER', grantable: 'NO' }),
    a => a.schemas.push({ permission: 'SELECT' }),
    a => a.tables.push({ schema_name: 'other', table_name: 'byte_videos', permission: 'SELECT', grantable: 'NO' }),
    a => a.tables.push({ schema_name: 'flightcontrol', table_name: 'users', permission: 'SELECT', grantable: 'NO' }),
    a => a.columns.push({ schema_name: 'flightcontrol', table_name: 'users', column_name: 'password', permission: 'SELECT', grantable: 'NO' }),
    a => a.columns.push({ schema_name: 'flightcontrol', table_name: 'users', column_name: 'user_id', permission: 'SELECT', grantable: 'YES' }),
    a => a.grants.push('GRANT `some_admin_role` TO `user`@`%`'),
    a => a.grants.push('GRANT SELECT ON `flightcontrol`.`byte_videos` TO `user`@`%` WITH GRANT OPTION'),
  ];
  for (const fault of faults) { const actual = empty(); fault(actual); assert.throws(() => validateSourcePrivileges(policy, actual)); }
});
test('resume accepts a scoped subset, but final verification requires every exact grant', () => {
  const policy = expectedSourcePolicy('history'), actual = empty();
  validateSourcePrivileges(policy, actual);
  assert.throws(() => validateSourcePrivileges(policy, actual, true), /INCOMPLETE/);
  for (const [table, actions] of Object.entries(policy.tables)) for (const permission of actions)
    actual.tables.push({ schema_name: 'flightcontrol', table_name: table, permission, grantable: 'NO' });
  for (const [table, actions] of Object.entries(policy.columns)) for (const [permission, columns] of Object.entries(actions)) for (const column_name of columns)
    actual.columns.push({ schema_name: 'flightcontrol', table_name: table, column_name, permission, grantable: 'NO' });
  validateSourcePrivileges(policy, actual, true);
});
