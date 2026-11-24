import Icon from './Icon.jsx'

export default function PageBackLink({ to, navigate, label }) {
  return (
    <footer className="page-footer">
      <a className="page-back-link" href={to} onClick={event => navigate(to, event)}>
        <Icon name="back" /> {label || (to === '/discover' ? 'Back to Discover' : 'Back to Home')}
      </a>
    </footer>
  )
}
