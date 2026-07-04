export interface Logger {
  info(message: string, meta?: Record<string, unknown>): void;
  warn(message: string, meta?: Record<string, unknown>): void;
  error(message: string, meta?: Record<string, unknown>): void;
}

export const logger: Logger = {
  info(message, meta) {
    logToConsole('info', message, meta);
  },
  warn(message, meta) {
    logToConsole('warn', message, meta);
  },
  error(message, meta) {
    logToConsole('error', message, meta);
  },
};

function logToConsole(level: 'info' | 'warn' | 'error', message: string, meta?: Record<string, unknown>): void {
  const payload = meta ? ` ${JSON.stringify(meta)}` : '';
  const line = `[enterprise_ai_assistant] ${message}${payload}`;
  if (level === 'error') {
    console.error(line);
  } else if (level === 'warn') {
    console.warn(line);
  } else {
    console.log(line);
  }
}
