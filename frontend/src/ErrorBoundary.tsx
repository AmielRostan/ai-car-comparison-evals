import { Component, type ErrorInfo, type ReactNode } from 'react'

interface Props {
  children: ReactNode
  message: string
  resetKey: string | null // a new value tries again
}

/**
 * Shows a message instead of its children if they fail to render, so the rest stays usable.
 * Keep it mounted while its children change: a component that fails while being removed is
 * only caught by a boundary that stays.
 */
export class ErrorBoundary extends Component<Props, { failed: boolean }> {
  state = { failed: false }

  static getDerivedStateFromError() {
    return { failed: true }
  }

  componentDidCatch(error: unknown, info: ErrorInfo) {
    console.error('A part of the screen failed to render.', error, info.componentStack)
  }

  componentDidUpdate(previous: Props) {
    if (this.state.failed && previous.resetKey !== this.props.resetKey) {
      this.setState({ failed: false })
    }
  }

  render() {
    return this.state.failed ? <p role="alert">{this.props.message}</p> : this.props.children
  }
}
