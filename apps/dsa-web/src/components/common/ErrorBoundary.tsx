import React, { Component, type ReactNode } from 'react';
import { AlertTriangle, RefreshCcw } from 'lucide-react';
import { Button } from './Button';
import { uiText } from '../../i18n/translate';

interface ErrorBoundaryProps {
  children: ReactNode;
  fallback?: ReactNode;
  onReset?: () => void;
}

interface ErrorBoundaryState {
  hasError: boolean;
  error: Error | null;
}

export class ErrorBoundary extends Component<ErrorBoundaryProps, ErrorBoundaryState> {
  constructor(props: ErrorBoundaryProps) {
    super(props);
    this.state = { hasError: false, error: null };
  }

  static getDerivedStateFromError(error: Error): ErrorBoundaryState {
    return { hasError: true, error };
  }

  componentDidCatch(error: Error, errorInfo: React.ErrorInfo): void {
    console.error('ErrorBoundary caught an error:', error, errorInfo);
  }

  handleReset = (): void => {
    this.setState({ hasError: false, error: null });
    this.props.onReset?.();
  };

  render(): ReactNode {
    if (this.state.hasError) {
      if (this.props.fallback) {
        return this.props.fallback;
      }

      return (
        <div className="flex h-full w-full min-h-[200px] flex-col items-center justify-center rounded-2xl border border-red-500/20 bg-red-500/5 p-6 text-center animate-in fade-in duration-300">
          <div className="mb-4 rounded-full bg-red-500/10 p-3 text-red-500">
            <AlertTriangle className="h-8 w-8" />
          </div>
          <h3 className="mb-2 text-lg font-bold text-foreground">
            {uiText('auto.components.204')}
          </h3>
          <p className="mb-6 max-w-sm text-sm text-secondary-text">
            {this.state.error?.message || uiText('auto.components.205')}
          </p>
          <Button
            variant="outline"
            onClick={this.handleReset}
            className="gap-2"
          >
            <RefreshCcw className="h-4 w-4" />
            {uiText('auto.components.206')}
          </Button>
        </div>
      );
    }

    return this.props.children;
  }
}
