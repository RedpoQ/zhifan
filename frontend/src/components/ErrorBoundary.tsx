import { Component, Fragment, type ErrorInfo, type ReactNode } from 'react'

type ErrorBoundaryProps = {
  children: ReactNode
  fallback: (error: Error, reset: () => void) => ReactNode
}

type ErrorBoundaryState = {
  error: Error | null
  resetKey: number
}

/** Catches render errors for one isolated part of the interface. */
export class ErrorBoundary extends Component<ErrorBoundaryProps, ErrorBoundaryState> {
  state: ErrorBoundaryState = { error: null, resetKey: 0 }

  static getDerivedStateFromError(error: Error): Partial<ErrorBoundaryState> {
    return { error }
  }

  componentDidCatch(error: Error, info: ErrorInfo) {
    // Keep the original failure visible in developer tools; this boundary only contains it in the UI.
    console.error('ErrorBoundary caught a render error:', error, info.componentStack)
  }

  private reset = () => {
    this.setState((state) => ({ error: null, resetKey: state.resetKey + 1 }))
  }

  render() {
    if (this.state.error) return this.props.fallback(this.state.error, this.reset)

    return <Fragment key={this.state.resetKey}>{this.props.children}</Fragment>
  }
}

export type { ErrorBoundaryProps }

export default ErrorBoundary
