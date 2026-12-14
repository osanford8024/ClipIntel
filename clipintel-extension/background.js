async function configure(){ await chrome.sidePanel.setPanelBehavior({openPanelOnActionClick:true}); }
chrome.runtime.onInstalled.addListener(()=>configure().catch(console.error));
chrome.runtime.onStartup.addListener(()=>configure().catch(console.error));
configure().catch(console.error);
