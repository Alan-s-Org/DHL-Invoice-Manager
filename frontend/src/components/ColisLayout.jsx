import { NavLink, Outlet } from 'react-router-dom'

const TABS = [
  { to: '/tracking', label: 'Suivi' },
  { to: '/shipments', label: 'Expéditions' },
  { to: '/outgoing', label: 'Envois clients' },
]

/** Colis: the three parcel screens behind one tab, until they merge into one list. */
function ColisLayout() {
  return (
    <div>
      <nav aria-label="Colis" className="mb-4 -mx-3 md:mx-0 px-3 md:px-0 flex gap-1 overflow-x-auto border-b border-gray-200">
        {TABS.map((t) => (
          <NavLink
            key={t.to}
            to={t.to}
            className={({ isActive }) =>
              `px-3 py-2.5 text-sm font-medium whitespace-nowrap border-b-2 -mb-px ${
                isActive ? 'border-dhl-red text-gray-900' : 'border-transparent text-gray-500 hover:text-gray-800'
              }`
            }
          >
            {t.label}
          </NavLink>
        ))}
      </nav>
      <Outlet />
    </div>
  )
}

export default ColisLayout
