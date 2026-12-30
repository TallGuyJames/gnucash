import { forwardRef, type ElementType, type ReactNode } from 'react'

// Stand-in for react-remove-scroll (see the alias in vite.config.ts): renders what
// Radix asks for and nothing else.
type Props = {
  as?: ElementType
  children?: ReactNode
  allowPinchZoom?: boolean
  shards?: unknown
  enabled?: boolean
}

export const RemoveScroll = forwardRef<HTMLElement, Props>(function RemoveScroll(
  { as: Tag = 'div', allowPinchZoom: _pinch, shards: _shards, enabled: _enabled, ...rest },
  ref,
) {
  return <Tag ref={ref} {...rest} />
})
