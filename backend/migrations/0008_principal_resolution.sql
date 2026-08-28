-- Resolving a principal is a chicken-and-egg problem.
--
-- Every tenant-scoped read needs `app.tenant_id` set. But finding which tenants
-- a user belongs to means reading `memberships`, which is itself tenant-scoped.
-- On an unscoped connection the policy correctly returns nothing, so
-- authentication concluded that a freshly bootstrapped user belonged to no
-- organization.
--
-- The fix is a single narrowly-scoped SECURITY DEFINER function: it runs with
-- the definer's privileges, so policies do not apply inside it, and it returns
-- nothing but tenant identifiers for one user. Widening the `memberships`
-- policy instead would have relaxed a security boundary for every query, to
-- solve a problem that exists in exactly one place.

CREATE FUNCTION app_user_tenants(p_user_id uuid)
RETURNS TABLE (tenant_id uuid)
LANGUAGE sql
STABLE
SECURITY DEFINER
-- Pinning search_path is mandatory for a SECURITY DEFINER function. Without
-- it, a caller who can create objects in an earlier schema could shadow
-- `memberships` with their own table and have it read with elevated
-- privileges. pg_temp is listed last so a temporary object cannot take
-- precedence.
SET search_path = public, pg_temp
AS $$
    SELECT m.tenant_id
      FROM memberships m
     WHERE m.user_id = p_user_id
     ORDER BY m.created_at DESC
$$;

COMMENT ON FUNCTION app_user_tenants(uuid) IS
    'Tenants a user belongs to. SECURITY DEFINER because memberships is row-level secured and principal resolution runs before a tenant is known.';

-- Least privilege: only the application role may call it, and it is the only
-- privilege escalation in the schema.
REVOKE ALL ON FUNCTION app_user_tenants(uuid) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION app_user_tenants(uuid) TO knowledge_app;
