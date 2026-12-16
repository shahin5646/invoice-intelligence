export interface AppEnv {
  apiBaseUrl: string
  authProvider: string
}

function readEnv(): AppEnv {
  const apiBaseUrl = import.meta.env.VITE_API_BASE_URL
  if (!apiBaseUrl || typeof apiBaseUrl !== 'string') {
    throw new Error('VITE_API_BASE_URL is required in frontend/.env')
  }
  const authProvider =
    typeof import.meta.env.VITE_AUTH_PROVIDER === 'string' && import.meta.env.VITE_AUTH_PROVIDER
      ? import.meta.env.VITE_AUTH_PROVIDER
      : 'local_bearer'
  return {
    apiBaseUrl: apiBaseUrl.replace(/\/+$/, ''),
    authProvider,
  }
}

export const env: AppEnv = readEnv()
