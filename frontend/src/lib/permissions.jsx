import { createContext, useContext, useMemo } from 'react'

/**
 * Permissions des comptes observateurs (seers).
 *
 * Les proprietaires (connexion Odoo) ont tous les droits : can() et
 * canSection() renvoient true. Pour un observateur, les droits viennent de
 * authStatus.seer.permissions ({sections: [...], actions: [...]}).
 *
 * Le backend reste la vraie barriere (403) ; ce contexte sert uniquement a
 * masquer les elements d'interface non autorises.
 */
const defaultValue = {
  isSeer: false,
  seer: null,
  canSection: () => true,
  can: () => true,
}

const PermissionsContext = createContext(defaultValue)

export function PermissionsProvider({ authStatus, children }) {
  const value = useMemo(() => {
    if (!authStatus?.is_seer) return defaultValue
    const sections = authStatus.seer?.permissions?.sections || []
    const actions = authStatus.seer?.permissions?.actions || []
    return {
      isSeer: true,
      seer: authStatus.seer,
      canSection: (key) => sections.includes(key),
      can: (key) => actions.includes(key),
    }
  }, [authStatus])

  return (
    <PermissionsContext.Provider value={value}>
      {children}
    </PermissionsContext.Provider>
  )
}

export const usePermissions = () => useContext(PermissionsContext)
