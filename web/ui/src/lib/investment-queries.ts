import { useQuery } from '@tanstack/react-query'

import { api } from './api'
import type { Currency, Holding, HoldingTotal, Security } from './investments'
import type { Page } from './types'

export const useSecurities = () => useQuery({ queryKey: ['securities'], queryFn: () => api<Page<Security>>('GET', '/securities') })
export const useCurrencies = () => useQuery({ queryKey: ['currencies'], staleTime: Infinity, queryFn: () => api<Page<Currency>>('GET', '/currencies') })
export const useHoldings = () =>
  useQuery({ queryKey: ['holdings'], queryFn: () => api<Page<Holding> & { totals: HoldingTotal[] }>('GET', '/investments/holdings') })
