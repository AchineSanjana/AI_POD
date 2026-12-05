export function isPaddleScriptLoadError(error) {
  return /Failed to load Paddle\.js|Paddle\.js not available/i.test(error?.message || '');
}

export function paddleLoadErrorMessage(error) {
  if (isPaddleScriptLoadError(error)) {
    return 'This browser could not load Paddle Checkout from https://cdn.paddle.com/paddle/v2/paddle.js. Check that this address opens on this computer, allow it through any proxy or blocker, then reload this page.';
  }
  return error?.message || 'Could not load Paddle sandbox prices.';
}
