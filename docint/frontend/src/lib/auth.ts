const TOKEN_KEY = 'docint_bearer_token'
const ROLE_KEY = 'docint_user_role'

export function getToken(): string | null {
  return sessionStorage.getItem(TOKEN_KEY)
}

export function setToken(token: string, role?: string): void {
  sessionStorage.setItem(TOKEN_KEY, token)
  if (role) {
    sessionStorage.setItem(ROLE_KEY, role)
  }
}

export function getRole(): string | null {
  return sessionStorage.getItem(ROLE_KEY)
}

export function canReview(): boolean {
  const role = getRole()
  if (!role) return true
  return role === 'reviewer' || role === 'approver' || role === 'admin'
}

export function clearToken(): void {
  sessionStorage.removeItem(TOKEN_KEY)
  sessionStorage.removeItem(ROLE_KEY)
}

export function isAuthenticated(): boolean {
  return Boolean(getToken())
}
