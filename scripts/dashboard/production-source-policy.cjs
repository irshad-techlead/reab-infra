// Operator-only source identities. They cannot change application records,
// read authentication/financial identity fields or grant privileges onward.
function expectedSourcePolicy(role) {
  if (role === 'progress-cutover') return {
    tables: { byte_progress_authority: ['SELECT', 'UPDATE'], byte_view_flush_receipts: ['SELECT', 'INSERT', 'UPDATE'], byte_view_bonus: ['SELECT', 'INSERT', 'UPDATE'] },
    columns: {
      byte_videos: { SELECT: ['id','user_id','type','duration','real_views','total_views','bonus_released'], UPDATE: ['real_views','total_views'] },
      byte_watched: { SELECT: ['byte_watched_id','user_id','ip','byte_id','watched_till_time','created_at','session_id','bonus_booked'] },
    },
  };
  if (role === 'relay') return { tables: { analytics_domain_outbox: ['SELECT', 'UPDATE', 'DELETE'] }, columns: {} };
  if (role !== 'history') throw Error('SOURCE_ROLE_INVALID');
  const tables = Object.fromEntries([
    'byte_videos', 'read_articles', 'courses', 'following', 'analytics_creator_baselines',
    'analytics_membership_baselines', 'analytics_follow_transitions', 'analytics_lifecycle_changes',
    'analytics_collection_epochs', 'analytics_aggregate_versions', 'analytics_retained_changes',
    'byte_likes', 'byte_comments', 'byte_reposts', 'byte_video_share', 'byte_wish_list',
    'byte_watched', 'article_likes', 'course_discussions', 'read_history', 'course_views',
    'article_bookmark', 'course_wishlist',
  ].map(table => [table, ['SELECT']]));
  return { tables, columns: {
    users: { SELECT: ['user_id', 'is_active', 'is_deleted', 'birth_date_source', 'birth_date', 'gender', 'country', 'city'] },
    affiliates: { SELECT: ['id', 'status', 'user_id'] },
    affiliate_conversions: { SELECT: ['affiliate_id', 'commission_usd', 'status', 'created_at'] },
    analytics_collection_scope: {
      SELECT: ['user_id', 'tracked_actor', 'tracked_creator'],
      INSERT: ['user_id', 'capture_actor', 'capture_creator', 'expires_ms', 'tracked_actor', 'tracked_creator'],
      UPDATE: ['tracked_actor', 'tracked_creator'],
    },
    analytics_retained_scope: { SELECT: ['owner_id'], INSERT: ['owner_id'] },
    // A committed import acknowledges only its correction journal entries.
    // It cannot change the retained source record or correction payload.
    analytics_retained_changes: { UPDATE: ['applied'] },
  } };
}

function validateSourcePrivileges(policy, actual, complete = false) {
  if (actual.global.some(row => row.permission !== 'USAGE' || row.grantable !== 'NO') || actual.schemas.length ||
      actual.grants.some(line => !/^GRANT (USAGE|SELECT|INSERT|UPDATE|DELETE)\b/.test(line) || !line.includes(' ON ') || line.includes('WITH GRANT OPTION')))
    throw Error('SOURCE_PRIVILEGES_REQUIRE_REVIEW');
  const found = new Set();
  for (const row of actual.tables) {
    if (row.schema_name !== 'flightcontrol' || row.grantable !== 'NO' || !policy.tables[row.table_name]?.includes(row.permission))
      throw Error('SOURCE_PRIVILEGES_REQUIRE_REVIEW');
    found.add(`table:${row.table_name}:${row.permission}`);
  }
  for (const row of actual.columns) {
    if (row.schema_name !== 'flightcontrol' || row.grantable !== 'NO' ||
        !(policy.tables[row.table_name]?.includes(row.permission) || policy.columns[row.table_name]?.[row.permission]?.includes(row.column_name)))
      throw Error('SOURCE_PRIVILEGES_REQUIRE_REVIEW');
    found.add(`column:${row.table_name}:${row.permission}:${row.column_name}`);
  }
  if (complete) {
    for (const [table, actions] of Object.entries(policy.tables))
      for (const action of actions) if (!found.has(`table:${table}:${action}`)) throw Error('SOURCE_PRIVILEGES_INCOMPLETE');
    for (const [table, actions] of Object.entries(policy.columns))
      for (const [action, columns] of Object.entries(actions))
        for (const column of columns) if (!found.has(`column:${table}:${action}:${column}`)) throw Error('SOURCE_PRIVILEGES_INCOMPLETE');
  }
}
module.exports = { expectedSourcePolicy, validateSourcePrivileges };
