import { fireEvent, render, screen, waitFor } from '@testing-library/react'
import { MemoryRouter } from 'react-router'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { api } from '@/lib/api'
import { clearToken, getToken } from '@/lib/auth'
import { ContractsPage } from '@/pages/Contracts'
import { PasswordResetPage } from '@/pages/PasswordReset'
import { SignupPage } from '@/pages/Signup'

describe('Signup, PasswordReset, and Contracts', () => {
  beforeEach(() => {
    clearToken()
    vi.restoreAllMocks()
  })

  it('creates an account on signup and stores access token', async () => {
    vi.spyOn(api, 'signup').mockResolvedValue({
      access_token: 'signup-tok',
      tenant_id: 't-new',
      user_id: 'u-new',
      role: 'admin',
      email_verified: false,
      verification_token: 'v-tok',
    })

    render(
      <MemoryRouter>
        <SignupPage />
      </MemoryRouter>,
    )

    fireEvent.change(screen.getByLabelText(/organization name/i), { target: { value: 'Dhaka Co' } })
    fireEvent.change(screen.getByLabelText(/username/i), { target: { value: 'alice' } })
    fireEvent.change(screen.getByLabelText(/email/i), { target: { value: 'alice@example.com' } })
    fireEvent.change(screen.getByLabelText(/password/i), { target: { value: 'password123' } })
    fireEvent.click(screen.getByRole('button', { name: /create account/i }))

    await waitFor(() => {
      expect(api.signup).toHaveBeenCalledWith({
        organization_name: 'Dhaka Co',
        username: 'alice',
        email: 'alice@example.com',
        password: 'password123',
      })
      expect(getToken()).toBe('signup-tok')
    })
  })

  it('requests and confirms password reset', async () => {
    vi.spyOn(api, 'requestPasswordReset').mockResolvedValue({
      requested: true,
      reset_token: 'rst-123',
    })
    vi.spyOn(api, 'confirmPasswordReset').mockResolvedValue({ reset: true })

    render(
      <MemoryRouter>
        <PasswordResetPage />
      </MemoryRouter>,
    )

    fireEvent.change(screen.getByLabelText(/account email/i), { target: { value: 'a@example.com' } })
    fireEvent.click(screen.getByRole('button', { name: /request reset token/i }))

    await waitFor(() => {
      expect(screen.getByText(/rst-123/)).toBeInTheDocument()
    })

    fireEvent.change(screen.getByLabelText(/reset token/i), { target: { value: 'rst-123' } })
    fireEvent.change(screen.getByLabelText(/new password/i), { target: { value: 'newpass123' } })
    fireEvent.click(screen.getByRole('button', { name: /confirm new password/i }))

    await waitFor(() => {
      expect(api.confirmPasswordReset).toHaveBeenCalledWith('rst-123', 'newpass123')
      expect(screen.getByText(/password updated/i)).toBeInTheDocument()
    })
  })

  it('searches contract clauses and renders citations', async () => {
    vi.spyOn(api, 'searchContractClauses').mockResolvedValue({
      query: 'bangladesh',
      results: [
        {
          id: 'c-row-1',
          document_id: '12345678-0000-0000-0000-000000000001',
          clause_id: 'c1',
          category: 'governing_law',
          page: 2,
          quote: 'This agreement shall be governed by the laws of Bangladesh.',
          rrf_score: 0.032,
          rerank_score: 0.85,
        },
      ],
    })

    render(
      <MemoryRouter>
        <ContractsPage />
      </MemoryRouter>,
    )

    fireEvent.change(screen.getByLabelText(/clause search query/i), {
      target: { value: 'bangladesh' },
    })
    fireEvent.click(screen.getByRole('button', { name: /^search$/i }))

    await waitFor(() => {
      expect(screen.getByText('governing_law')).toBeInTheDocument()
      expect(screen.getByText(/laws of Bangladesh/i)).toBeInTheDocument()
    })
  })
})
