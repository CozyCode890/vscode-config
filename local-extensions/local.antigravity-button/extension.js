const vscode = require('vscode');
exports.activate = (context) => context.subscriptions.push(
  vscode.commands.registerCommand('antigravityButton.open', async () => {
    // Move once; afterwards respect wherever the user drags the view.
    if (!context.globalState.get('moved')) {
      try {
        await vscode.commands.executeCommand('vscode.moveViews', {
          viewIds: ['antigravity.panel'],
          destinationId: 'workbench.view.extension.antigravity-secondary'
        });
        await context.globalState.update('moved', true);
      } catch (e) {
        vscode.window.showWarningMessage('Could not move Antigravity: ' + e.message);
      }
    }
    await vscode.commands.executeCommand('antigravity.panel.focus');
  }));
