// Never a native browser popup ("host:3000 says ..."): the app's confirm dialog (useConfirm in
// components/ui/confirm-dialog.tsx), a toast, or a dialog with a field instead - docs/UI-STYLE.md, "Confirmations and messages".
// Used by eslint.config.mjs (editors, `npm run lint`) and by eslint.popups.config.mjs, which CI runs on the whole
// frontend (`npm run lint:popups`, .github/workflows/lint.yml).
export const noNativePopups = {
  "no-alert": "error",
  "no-restricted-globals": ["error",
    ...["alert", "confirm", "prompt"].map((name) => ({
      name,
      message: `No native ${name}(): use useConfirm() (components/ui/confirm-dialog) or a toast - docs/UI-STYLE.md.`,
    })),
  ],
};
