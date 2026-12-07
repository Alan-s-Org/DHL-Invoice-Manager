/**
 * UI Components - Design System
 *
 * This file exports all reusable UI components for the DHL Invoice Manager.
 * Import components from here for consistent styling across the app.
 *
 * @example
 * import { Button, Badge, Card, Spinner, Skeleton } from './components/ui'
 */

// Button components
export { Button, IconButton } from './Button'

// Badge components
export {
  Badge,
  PaymentStatusBadge,
  TrackingStatusBadge,
  InvoiceTypeBadge,
  CountBadge,
} from './Badge'

// Card components
export {
  Card,
  CardHeader,
  CardBody,
  CardFooter,
  StatCard,
  ProgressCard,
} from './Card'

// Loading components
export { Spinner, LoadingOverlay, LoadingDots } from './Spinner'
export {
  Skeleton,
  SkeletonText,
  SkeletonTitle,
  SkeletonAvatar,
  SkeletonButton,
  SkeletonCard,
  SkeletonStatCard,
  SkeletonTable,
  SkeletonList,
  SkeletonInvoiceRow,
  SkeletonDetail,
} from './Skeleton'
